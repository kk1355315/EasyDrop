import io
import sqlite3
import struct
import urllib.error
from urllib.parse import quote, urlsplit

from fastapi.testclient import TestClient
import pytest

from app import main
from desktop.receiver import Receiver, safe_filename
from desktop.notifications import receipt_text
from desktop.clipboard import file_drop_payload


@pytest.fixture
def pc_client(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "LOGIN_PASSWORD", "test-password")
    monkeypatch.setattr(main, "SESSION_SECRET", "test-secret")
    monkeypatch.setattr(main, "PULL_TOKEN", "ipad-token")
    monkeypatch.setattr(main, "PC_PULL_TOKEN", "pc-token")
    monkeypatch.setattr(main, "PUBLIC_BASE_URL", "https://example.test/drop")
    monkeypatch.setattr(main, "FILES_DIR", tmp_path / "files")
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "drop.sqlite3")
    notifications = []
    monkeypatch.setattr(main, "send_trigger_email", lambda *args: notifications.append(args))
    with TestClient(main.app, base_url="https://example.test") as client:
        client.post("/drop/login", data={"password": "test-password"})
        yield client, notifications


IPAD = {"Authorization": "Bearer ipad-token"}
PC = {"Authorization": "Bearer pc-token"}


def test_targets_are_separate_and_ipad_api_stays_compatible(pc_client):
    client, notifications = pc_client
    assert client.post("/drop/upload", files={"files": ("ipad.txt", b"ipad")}).status_code == 200
    assert client.post("/drop/upload", data={"target": "pc"}, files={"files": ("pc.txt", b"pc")}).status_code == 200
    assert len(notifications) == 1
    ipad = client.get("/drop/api/pending", headers=IPAD).json()
    pc = client.get("/drop/api/pc/pending", headers=PC).json()
    assert [item["name"] for item in ipad] == ["ipad.txt"]
    assert [item["name"] for item in pc] == ["pc.txt"]
    assert pc[0]["download_url"] == f"https://example.test/drop/api/pc/file/{pc[0]['id']}"
    assert client.get("/drop/api/pc/pending", headers=IPAD).status_code == 401
    assert client.get("/drop/api/pending", headers=PC).status_code == 401
    for prefix, token, wrong_item in [("/drop/api", IPAD, pc[0]), ("/drop/api/pc", PC, ipad[0])]:
        assert client.get(f"{prefix}/file/{wrong_item['id']}", headers=token).status_code == 404
        assert client.post(f"{prefix}/ack/{wrong_item['id']}", headers=token).status_code == 404
    assert client.get(pc[0]["download_url"], headers=PC).content == b"pc"
    assert client.post(pc[0]["ack_url"], headers=PC).status_code == 200
    assert len(client.get("/drop/api/pending", headers=IPAD).json()) == 1


def test_pc_share_manifest_login_and_no_email(pc_client):
    client, notifications = pc_client
    manifest = client.get("/drop-pc/manifest.webmanifest").json()
    assert manifest["name"] == "发到电脑"
    assert manifest["id"] == manifest["scope"] == manifest["start_url"] == "/drop-pc/"
    assert manifest["share_target"]["action"] == "/drop-pc/share"
    page = client.get("/drop-pc/").text
    assert '<base href="/drop-pc/">' in page
    assert 'href="manifest.webmanifest"' in page
    assert 'data-target="pc"' in page
    response = client.post("/drop/pc/share", files={"files": ("photo.jpg", b"photo")})
    assert response.status_code == 200
    assert "等待电脑在线后自动保存" in response.text
    assert notifications == []
    assert len(client.get("/drop/api/pc/pending", headers=PC).json()) == 1
    client.cookies.clear()
    assert client.post("/drop/pc/share", files={"files": ("bad.txt", b"bad")}).status_code == 401
    assert 'action="login"' in client.get("/drop-pc/").text
    response = client.post("/drop/pc/login", data={"password": "test-password"}, follow_redirects=False)
    assert response.headers["location"] == "/drop-pc/"


def test_install_scopes_do_not_overlap_and_login_registers_workers(pc_client):
    client, _ = pc_client
    ipad = client.get("/drop/manifest.webmanifest").json()
    pc = client.get("/drop-pc/manifest.webmanifest").json()
    assert not pc["scope"].startswith(ipad["scope"])
    assert not ipad["scope"].startswith(pc["scope"])
    assert ipad["id"] == ipad["start_url"] == "/drop/"
    assert ipad["share_target"]["action"] == "/drop/share"
    assert client.get("/drop/pc/", follow_redirects=False).headers["location"] == "/drop-pc/"
    client.cookies.clear()
    for prefix in ("/drop", "/drop-pc"):
        page = client.get(prefix + "/").text
        assert 'src="/drop/static/install.js"' in page
        assert client.get(prefix + "/sw.js").headers["service-worker-allowed"] == prefix + "/"
        assert client.head(prefix + "/manifest.webmanifest").status_code == 200
    response = client.post("/drop-pc/login", data={"password": "test-password"}, follow_redirects=False)
    assert response.headers["location"] == "/drop-pc/"
    assert 'id="upload-form"' in client.get("/drop/").text
    assert 'id="upload-form"' in client.get("/drop-pc/").text


def test_shares_accept_text_urls_and_legacy_file_field_names(pc_client):
    client, notifications = pc_client
    assert client.post("/drop/share", data={"text": "https://example.test/hello"}).status_code == 200
    item = client.get("/drop/api/pending", headers=IPAD).json()[0]
    assert client.get(item["download_url"], headers=IPAD).content == b"https://example.test/hello"
    assert client.post("/drop/share", files={"file": ("old.jpg", b"photo", "image/jpeg")}).status_code == 200
    assert client.post("/drop-pc/share", files={"files": ("pc.jpg", b"photo", "image/jpeg")}).status_code == 200
    assert len(notifications) == 2
    assert client.post("/drop/share", data={"text": ""}).status_code == 400
    assert client.get("/drop/share", follow_redirects=False).status_code == 303


def test_existing_ipad_shortcut_query_token_still_works(pc_client):
    client, _ = pc_client
    client.post("/drop/upload", files={"files": ("ipad.txt", b"shortcut")})
    item = client.get("/drop/api/pending?token=ipad-token").json()[0]
    assert client.get(f"/drop/api/file/{item['id']}?token=ipad-token").content == b"shortcut"
    assert client.post(f"/drop/api/ack/{item['id']}?token=ipad-token").status_code == 200
    assert client.get("/drop/api/pc/pending?token=pc-token").status_code == 401


def test_unconfigured_pc_does_not_accept_files(pc_client, monkeypatch):
    client, _ = pc_client
    monkeypatch.setattr(main, "PC_PULL_TOKEN", "")
    assert client.post("/drop/upload", data={"target": "pc"}, files={"files": ("a", b"a")}).status_code == 503
    assert client.post("/drop/pc/share", files={"files": ("a", b"a")}).status_code == 503
    assert client.get("/drop/api/pc/pending", headers=PC).status_code == 401
    assert client.post("/drop/upload", data={"target": "other"}, files={"files": ("a", b"a")}).status_code == 422


def test_old_database_migrates_files_to_ipad(tmp_path, monkeypatch):
    path = tmp_path / "old.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE files (id TEXT PRIMARY KEY, original_name TEXT, stored_name TEXT, mime TEXT, size INTEGER, sha256 TEXT, created_at INTEGER, acknowledged_at INTEGER)")
        db.execute("INSERT INTO files VALUES ('old', 'old.txt', 'old', 'text/plain', 3, 'hash', 1, NULL)")
    monkeypatch.setattr(main, "DB_PATH", path)
    monkeypatch.setattr(main, "FILES_DIR", tmp_path / "files")
    main.init_db()
    main.init_db()
    with main.db() as db:
        row = db.execute("SELECT * FROM files WHERE id='old'").fetchone()
        assert row["target"] == "ipad"
        assert row["original_name"] == "old.txt"


class TestOpener:
    __test__ = False

    def __init__(self, client, fail_ack=False, corrupt=False):
        self.client = client
        self.fail_ack = fail_ack
        self.corrupt = corrupt

    def open(self, request, timeout):
        path = urlsplit(request.full_url).path
        if self.fail_ack and "/ack/" in path:
            self.fail_ack = False
            raise OSError("temporary network failure")
        response = self.client.request(request.method, path, headers=dict(request.headers), content=request.data)
        if response.status_code >= 400:
            raise urllib.error.HTTPError(request.full_url, response.status_code, "error", {}, None)
        content = b"corrupt" if self.corrupt and "/file/" in path else response.content
        return io.BytesIO(content)


def receiver_config(tmp_path):
    return {"server_url": "https://example.test/drop", "token": "pc-token", "destination": str(tmp_path / "EasyDrop 收件")}


def test_receiver_full_flow_and_same_name_without_overwriting(pc_client, tmp_path):
    client, _ = pc_client
    destination = tmp_path / "EasyDrop 收件"
    destination.mkdir()
    (destination / "照片.txt").write_bytes(b"existing")
    for content in [b"one", b"two"]:
        client.post("/drop/pc/share", files={"files": ("照片.txt", content)})
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client))
    assert receiver.run_once()
    assert sorted(file.read_bytes() for file in destination.iterdir()) == [b"existing", b"one", b"two"]
    assert client.get("/drop/api/pc/pending", headers=PC).json() == []
    assert receiver.run_once()
    assert len(list(destination.iterdir())) == 3
    receiver.journal.close()


def test_ack_failure_and_restart_do_not_duplicate_download(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop/pc/share", files={"files": ("phone.txt", b"retry me")})
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client, fail_ack=True))
    assert not receiver.run_once()
    receiver.journal.close()
    assert len(client.get("/drop/api/pc/pending", headers=PC).json()) == 1
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client))
    assert receiver.run_once()
    assert [file.name for file in (tmp_path / "EasyDrop 收件").iterdir()] == ["phone.txt"]
    assert client.get("/drop/api/pc/pending", headers=PC).json() == []
    receiver.journal.close()


def test_corrupt_download_keeps_server_copy(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop/pc/share", files={"files": ("photo.jpg", b"original")})
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client, corrupt=True))
    assert not receiver.run_once()
    assert list((tmp_path / "EasyDrop 收件").iterdir()) == []
    assert len(client.get("/drop/api/pc/pending", headers=PC).json()) == 1
    receiver.journal.close()


def test_receipt_notification_is_grouped_and_not_repeated_on_ack_retry(pc_client, tmp_path):
    client, _ = pc_client
    for name in ("one.txt", "two.txt"):
        client.post("/drop-pc/share", files={"files": (name, b"received")})
    notices = []
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client, fail_ack=True), notifier=lambda files: notices.append(list(files)))
    assert not receiver.run_once()
    assert len(notices) == 1
    assert len(notices[0]) == 2
    assert receiver.run_once()
    assert len(notices) == 1
    receiver.journal.close()


def test_notification_failure_does_not_break_receiving(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop-pc/share", files={"files": ("safe.txt", b"saved")})
    def broken_notification(files):
        raise OSError("notifications disabled")
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client), notifier=broken_notification)
    assert receiver.run_once()
    assert (tmp_path / "EasyDrop 收件" / "safe.txt").read_bytes() == b"saved"
    assert client.get("/drop/api/pc/pending", headers=PC).json() == []
    receiver.journal.close()


def test_pages_have_no_cross_install_links(pc_client):
    client, _ = pc_client
    for prefix in ("/drop/", "/drop-pc/"):
        page = client.get(prefix).text
        assert "安装“发到电脑”分享入口" not in page
        assert "打开“发到 iPad”入口" not in page
        assert 'id="install"' in page


def test_receipt_text_includes_file_count_and_names(tmp_path):
    title, text = receipt_text([tmp_path / "照片.jpg", tmp_path / "notes.txt"], folder="手机传来的")
    assert "2 个文件" in title
    assert "照片.jpg" in text and "notes.txt" in text
    assert "手机传来的" in text


def test_received_documents_are_only_saved_and_never_copied(pc_client, tmp_path):
    client, _ = pc_client
    for name in ("report.pdf", "notes.txt"):
        client.post("/drop-pc/share", files={"files": (name, b"received")})
    events = []
    receiver = Receiver(
        receiver_config(tmp_path), tmp_path / "state", TestOpener(client, fail_ack=True),
        clipboard=lambda files: events.append(("copy", list(files))),
        image_clipboard=lambda files: events.append(("images", list(files))),
        notifier=lambda files: events.append(("notify", list(files))),
    )
    assert not receiver.run_once()
    assert not receiver.clipboard_copied
    assert [event[0] for event in events] == ["notify"]
    assert len(events[0][1]) == 2
    assert all(path.is_file() for path in events[0][1])
    assert receiver.run_once()
    assert len(events) == 1
    assert receiver.run_once()
    assert len(events) == 1
    receiver.journal.close()


def test_clipboard_failure_keeps_saved_file_and_still_notifies(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop-pc/share", files={"files": ("safe.txt", b"saved")})
    notices = []
    def busy_clipboard(files):
        raise OSError("clipboard busy")
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client), clipboard=busy_clipboard, notifier=lambda files: notices.extend(files))
    assert receiver.run_once()
    assert not receiver.clipboard_copied
    assert notices[0].read_bytes() == b"saved"
    assert client.get("/drop/api/pc/pending", headers=PC).json() == []
    receiver.journal.close()


def test_corrupt_files_do_not_change_clipboard(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop-pc/share", files={"files": ("photo.jpg", b"original")})
    copies = []
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client, corrupt=True), clipboard=lambda files: copies.extend(files))
    assert not receiver.run_once()
    assert copies == []
    receiver.journal.close()


def test_windows_file_clipboard_payload_supports_unicode_and_multiple_files(tmp_path):
    paths = [tmp_path / "照片 📷.jpg", tmp_path / "notes.txt"]
    payload = file_drop_payload(paths)
    assert struct.unpack("<IiiII", payload[:20]) == (20, 0, 0, 0, 1)
    names = payload[20:].decode("utf-16-le")
    assert names.endswith("\0\0")
    assert names[:-2].split("\0") == [str(path.resolve()) for path in paths]
    with pytest.raises(ValueError):
        file_drop_payload([])


def test_receipt_only_reports_clipboard_copy_when_it_succeeded(tmp_path):
    paths = [tmp_path / "photo.jpg"]
    assert "Ctrl+V" in receipt_text(paths, clipboard_copied=True)[1]
    assert "Ctrl+V" not in receipt_text(paths, clipboard_copied=False)[1]


@pytest.mark.parametrize("value,expected", [("../../phone.txt", "phone.txt"), ("C:\\folder\\照片.jpg", "照片.jpg"), ("CON.txt", "_CON.txt"), ("..", "file"), ("a?.txt. ", "a_.txt")])
def test_windows_filename_safety(value, expected):
    assert safe_filename(value) == expected


@pytest.mark.parametrize("prefix", ["/drop", "/drop-pc"])
def test_phone_inbox(pc_client, prefix):
    client, notifications = pc_client
    upload = client.post(prefix + "/upload", data={"target": "phone"},
                         files={"files": ("图片.jpg", b"photo", "image/jpeg")}).json()
    assert upload["target"] == "phone"
    assert not notifications
    inbox = prefix + "/inbox"
    item, = client.get(inbox).json()
    assert item["name"] == "图片.jpg"
    url = inbox + "/" + item["id"]
    for api, token in [("/drop/api", IPAD), ("/drop/api/pc", PC)]:
        assert client.get(api + "/pending", headers=token).json() == []
        assert client.get(api + "/file/" + item["id"], headers=token).status_code == 404
        assert client.post(api + "/ack/" + item["id"], headers=token).status_code == 404
    assert client.get(url).content == b"photo"
    assert client.get(url).content == b"photo"
    other = client.post(prefix + "/upload", files={"files": ("a", b"a")}).json()["files"][0]
    assert client.get(inbox + "/" + other["id"]).status_code == 404
    assert client.post(inbox + "/" + other["id"] + "/ack").status_code == 404
    client.cookies.clear()
    assert client.get(inbox, headers=PC).status_code == 401
    assert client.get(url).status_code == 401
    assert client.post(url + "/ack").status_code == 401
    client.post("/drop/login", data={"password": "test-password"})
    assert client.post(url + "/ack").status_code == 200
    assert client.get(url).status_code == 404
    assert client.get(inbox).json() == []


@pytest.mark.parametrize("source,target", [("pc", "ipad"), ("pc", "phone"), ("ipad", "pc"), ("ipad", "phone"), ("phone", "pc"), ("phone", "ipad")])
def test_native_share(pc_client, source, target):
    client, notifications = pc_client
    client.cookies.clear()
    path = f"/drop/send/{source}/{target}"
    headers = {"X-EasyDrop-Key": main.sender_key(source)}
    assert client.post(path, headers=PC).status_code == 401
    for other in {"pc", "ipad", "phone"} - {source}:
        assert client.post(path, headers={"X-EasyDrop-Key": main.sender_key(other)}).status_code == 401
    assert client.post(f"/drop/send/{source}/{source}", headers=headers).status_code == 400
    assert client.get("/drop/inbox", headers=headers).status_code == 401
    assert client.post(path, headers=headers).status_code == 400
    result = client.post(path, headers=headers, files=[("files", ("一.txt", b"one")), ("files", ("b", b"two"))])
    assert result.status_code == 200
    assert result.json()["target"] == target
    assert len(result.json()["files"]) == 2
    assert client.post(path, headers=headers, data={"text": "测试"}).status_code == 200
    assert len(notifications) == (2 if target == "ipad" else 0)


def test_phone_receiver_and_setup(pc_client):
    client, _ = pc_client
    assert client.get("/drop/setup/").status_code == 200
    cfg = client.get("/drop/setup/config/phone").json()
    assert cfg["url"].endswith("/send/ipad/phone")
    enrolled = client.post("/drop/api/phone/enroll").json()
    token = enrolled["token"]
    assert enrolled["send"] == main.sender_key("phone")
    client.cookies.clear()
    assert client.post("/drop/api/phone/enroll").status_code == 401
    assert client.get("/drop/setup/config/phone").status_code == 401
    assert client.get("/drop/api/phone/pending", headers=PC).status_code == 401
    auth = {"Authorization": "Bearer " + token}
    assert client.get("/drop/api/pc/pending", headers=auth).status_code == 401
    assert client.get("/drop/api/pending", headers=auth).status_code == 401
    result = client.post(cfg["url"], headers={"X-EasyDrop-Key": cfg["key"]},
                         files={"files": ("中文.png", b"image", "application/octet-stream")})
    assert result.status_code == 200
    item, = client.get("/drop/api/phone/pending?wait=true", headers=auth).json()
    assert item["mime"] == "image/png"
    assert client.get(item["download_url"], headers=auth).content == b"image"
    assert client.post(item["ack_url"], headers=auth).status_code == 200
    assert client.get("/drop/api/phone/pending", headers=auth).json() == []
    assert client.post("/drop/login", data={"password": "test-password", "setup": "true"}).url.path == "/drop/setup/"


def test_text_clipboard_no_file_or_duplicate_on_ack_retry(pc_client, tmp_path):
    client, _ = pc_client
    value = "  第一行\n第二行 😊  "
    client.post("/drop-pc/share", data={"text": value}).raise_for_status()
    copied = []
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client, fail_ack=True),
                        clipboard=copied.append)
    assert not receiver.run_once()
    assert receiver.run_once()
    assert copied == [value]
    assert not list(receiver.destination.iterdir())
    receiver.journal.close()


def test_failed_copy_leaves_text_for_retry(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop-pc/share", data={"text": "test"}).raise_for_status()
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client),
                        clipboard=lambda _: (_ for _ in ()).throw(OSError("busy")))
    assert not receiver.run_once()
    assert client.get("/drop/api/pc/pending", headers=PC).json()[0]["kind"] == "text"
    receiver.journal.close()


@pytest.mark.parametrize("target", ["phone", "ipad"])
def test_text_and_same_name_file_are_distinct(pc_client, target):
    client, _ = pc_client
    path = "/drop/send/pc/" + target
    headers = {"X-EasyDrop-Key": main.sender_key("pc")}
    client.post(path, headers=headers, data={"text": "hello"}).raise_for_status()
    client.post(path, headers=headers, files={"files": ("分享内容.txt", b"file")}).raise_for_status()
    auth = IPAD if target == "ipad" else {"Authorization": "Bearer " + main.phone_key()}
    pending = "/drop/api/pending" if target == "ipad" else "/drop/api/phone/pending"
    items = client.get(pending, headers=auth).json()
    assert [item["kind"] for item in items] == ["text", "file"]
    if target == "ipad":
        assert client.get("/drop/ipad-text", headers=headers).status_code == 401
        config = client.get("/drop/setup/config/clipboard").json()
        text_auth = {"X-EasyDrop-Key": config["key"]}
        obj, = client.get(config["url"], headers=text_auth).json()["items"]
        assert obj["text"] == "hello"
        assert client.post(config["url"] + "/" + items[1]["id"], headers=text_auth).status_code == 404
        client.post(obj["ack"], headers=text_auth).raise_for_status()
        assert client.get(pending, headers=auth).json() == items[1:]


def test_pc_image_copy_and_ack_retry(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop/send/ipad/pc", files={"files": ("image.JPG", b"picture")},
                headers={"X-EasyDrop-Key":main.sender_key("ipad")}).raise_for_status()
    copies = []
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client, fail_ack=True),
                        image_clipboard=copies.append)
    assert not receiver.run_once()
    assert receiver.images_copied and copies[0][0].read_bytes() == b"picture"
    assert receiver.run_once() and len(copies) == 1
    assert "图片已复制" in receipt_text(copies[0], images_copied=True)[1]
    receiver.journal.close()


def test_pc_multiple_pictures_text_priority(pc_client, tmp_path):
    client, _ = pc_client
    copies = []
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client),
                        clipboard=copies.append, image_clipboard=copies.append)
    for name in ("a.jpg", "b.png", "c.pdf"):
        client.post("/drop-pc/share", files={"files": (name, b"abc")})
    assert receiver.run_once()
    assert {p.name for p in copies[0]} == {"a.jpg", "b.png"}
    client.post("/drop-pc/share", data={"text": "hi"})
    client.post("/drop-pc/share", files={"files": ("d.jpg", b"abc")})
    assert receiver.run_once()
    assert len(copies) == 2 and copies[-1] == "hi"
    assert receiver.newly_saved[0].name == "d.jpg"
    receiver.journal.close()


def test_locked_desktop_retries_saved_image_without_redownload(pc_client, tmp_path):
    client, _ = pc_client
    client.post("/drop-pc/share", files={"files": ("locked.jpg", b"jpg")})
    def locked(paths):
        raise PermissionError()
    receiver = Receiver(receiver_config(tmp_path), tmp_path / "state", TestOpener(client), image_clipboard=locked)
    assert receiver.run_once()
    assert len(receiver.pending_images) == 1 and not receiver.images_copied
    assert client.get("/drop/api/pc/pending", headers=PC).json() == []
    copies = []
    receiver.image_clipboard = copies.append
    assert receiver.run_once() and receiver.images_copied
    assert receiver.run_once() and not receiver.images_copied
    assert len(copies) == 1 and copies[0][0].read_bytes() == b"jpg"
    receiver.journal.close()


def test_device_setup_gives_one_tap_configs_only_after_login(pc_client):
    client, _ = pc_client
    android = client.get("/drop/setup/device/android").json()["link"]
    assert android.startswith("intent://setup?") and "scheme=easydrop;package=xyz.easydrop.receive;" in android
    assert "base=https%3A%2F%2Fexample.test%2Fdrop" in android and "token=" + main.phone_key() in android
    assert "send=" + main.sender_key("phone") in android
    ipad = client.get("/drop/setup/device/ipad").json()
    assert ipad["server"] == "https://example.test" and ipad["token"] == "ipad-token" and ipad["subject"]
    command = client.get("/drop/setup/device/windows").json()["command"]
    assert "Tls12" in command and "https://example.test/drop/setup/client/install.ps1" in command
    assert "-Token 'pc-token'" in command and f"-SenderKey '{main.sender_key('pc')}'" in command
    client.cookies.clear()
    for device in ("android", "ipad", "windows"):
        assert client.get(f"/drop/setup/device/{device}").status_code == 401


def test_windows_setup_needs_pc_token(pc_client, monkeypatch):
    client, _ = pc_client
    monkeypatch.setattr(main, "PC_PULL_TOKEN", "")
    response = client.get("/drop/setup/device/windows")
    assert response.status_code == 503 and "enable-pc.sh" in response.json()["detail"]


def test_windows_client_sources_are_public_and_complete(pc_client):
    client, _ = pc_client
    client.cookies.clear()
    script = client.get("/drop/setup/client/install.ps1")
    assert script.status_code == 200 and script.headers["content-type"].startswith("text/plain")
    # Windows PowerShell 5.1 把无 BOM 的脚本按本地代码页（GBK）读，中文会吞掉换行，必须带 BOM
    for name in ("install.ps1", "build-sender.ps1"):
        assert client.get(f"/drop/setup/client/{name}").content.startswith(b"\xef\xbb\xbf")
    # install.ps1 下载的每个文件都必须能从服务器取到
    for name in ("build-sender.ps1", "EasyDrop.cs", "receiver.py", "notifications.py", "clipboard.py"):
        assert f"'{name}'" in script.text
        assert client.get(f"/drop/setup/client/{name}").status_code == 200
    assert client.get("/drop/setup/client/receiver.json").status_code == 422
    assert client.get("/drop/setup/client/..%2F.env").status_code in (404, 422)


def test_receiver_allows_http_only_for_loopback(tmp_path):
    base = {"token": "t", "destination": str(tmp_path / "in")}
    Receiver({**base, "server_url": "http://127.0.0.1:18832/drop"}, tmp_path)
    with pytest.raises(ValueError):
        Receiver({**base, "server_url": "http://example.test/drop"}, tmp_path)


def test_ipad_shortcut_downloads_keep_chinese_names_and_are_not_sniffed(pc_client):
    client, _ = pc_client
    for package, name in [("receive.shortcut", "接收文件新"), ("phone.shortcut", "发到手机"),
                          ("pc.shortcut", "发到电脑"), ("clipboard.shortcut", "接收文字")]:
        response = client.get(f"/drop/setup/{package}")
        assert response.status_code == 200 and response.content.startswith(b"AEA1")
        disposition = response.headers["content-disposition"]
        assert f'filename="{package}"' in disposition
        assert "filename*=UTF-8''" + quote(name + ".shortcut") in disposition
        assert response.headers["x-content-type-options"] == "nosniff"


def test_phone_chunks_retry_and_commit(pc_client):
    client, notifications = pc_client
    batch = "d78167ff-37c9-4ed8-ae03-e5afd82a243d"
    path = "/drop/send/phone/ipad/chunks/" + batch
    headers = {"X-EasyDrop-Key": main.sender_key("phone")}
    boundary = "------EasyDrop" + batch
    body = (f'{boundary}\r\nContent-Disposition: form-data; name="files"; filename="照片.jpg"\r\n'
            f'Content-Type: image/jpeg\r\n\r\nhello\r\n{boundary}--\r\n').encode()

    def post(offset, data=b"", count=0):
        return client.post(path, headers=headers, params={"offset": offset, "count": count}, content=data)

    assert client.post(path + "?offset=0", content=body).status_code == 401
    assert post(1, body).status_code == 409
    assert post(0, body[:20]).status_code == 200
    assert post(0, body[:20]).status_code == 200
    assert post(0, b"other").status_code == 409
    assert post(20, count=1).status_code == 400
    assert post(20, body[20:]).status_code == 200
    assert post(len(body), count=2).status_code == 409
    assert not client.get("/drop/api/pending", headers=IPAD).json()
    for _ in range(2):
        assert post(len(body), count=1).status_code == 200
    assert notifications == [(1, ["照片.jpg"])]
    item, = client.get("/drop/api/pending", headers=IPAD).json()
    assert client.get(item["download_url"], headers=IPAD).content == b"hello"
    assert not list(main.FILES_DIR.glob("*.part"))


def test_parallel_phone_parts_out_of_order(pc_client, monkeypatch):
    client, _ = pc_client
    batch = "18db87d3-db4a-4321-bbd8-590214886e47"
    path = "/drop/send/phone/pc/chunks/" + batch
    boundary = "------EasyDrop" + batch
    body = (f'{boundary}\r\nContent-Disposition: form-data; name="files"; filename="a.jpg"\r\n'
            f'Content-Type: image/jpeg\r\n\r\nphoto\r\n{boundary}--\r\n').encode()
    split = len(body) - 3
    monkeypatch.setattr(main, "PARALLEL_BYTES", split)

    def post(offset, data=b"", count=0):
        return client.post(path, headers={"X-EasyDrop-Key": main.sender_key("phone")},
                           params={"parallel": True, "offset": offset, "count": count}, content=data)

    assert post(split, body[split:]).status_code == 200
    assert post(len(body), count=1).status_code == 409
    assert post(1, b"x").status_code == 400
    assert post(0, body).status_code == 413
    assert post(0, body[:split]).status_code == 200
    assert post(0, b"conflict").status_code == 409
    assert post(0, body[:split]).status_code == 200
    assert post(len(body), count=1).status_code == 200
    assert post(len(body), count=1).status_code == 200
    item, = client.get("/drop/api/pc/pending", headers=PC).json()
    assert client.get(item["download_url"], headers=PC).content == b"photo"
    assert not list(main.FILES_DIR.glob("*.part"))


def test_ipad_share_chunks_verify_before_delivery(pc_client, monkeypatch):
    import base64
    import hashlib
    client, _ = pc_client
    monkeypatch.setattr(main, "PARALLEL_BYTES", 8)
    url = "/drop/send/ipad/pc"

    def send(**fields):
        return client.post(url, headers={"X-EasyDrop-Key": main.sender_key("ipad")},
                           files={k: (None, str(v)) for k, v in fields.items()})

    batch = send(operation="begin").json()["batch"]
    data = b"\xff\x00\x01\x82\xfe\xaa\x11"
    parts = [base64.b64encode(data[:6]).decode(), base64.b64encode(data[6:]).decode()]
    assert send(operation="part", batch=batch, piece=parts[1], index=2).status_code == 409
    for i in [1, 1, 2]:
        assert send(operation="part", batch=batch, piece=parts[i-1], index=i).status_code == 200
    assert send(operation="finish", batch=batch, sha256="incorrect").status_code == 409
    assert client.get("/drop/api/pc/pending", headers=PC).json() == []
    for _ in range(2):
        assert send(operation="finish", batch=batch, sha256=hashlib.sha256(data).hexdigest(),
                    name="测试", extension="mov").status_code == 200
    item, = client.get("/drop/api/pc/pending", headers=PC).json()
    assert item["name"] == "测试.mov"
    assert client.get(item["download_url"], headers=PC).content == data


def test_chunk_auth_and_source_isolation(pc_client):
    client, _ = pc_client
    suffix = "/phone/chunks/46b13870-7631-424d-8013-9398e9ed3bc4?offset=0&parallel=true"
    url = "/drop/send/pc" + suffix
    assert client.post(url, content=b"pc").status_code == 401
    assert client.post(url, content=b"pc", headers={"X-EasyDrop-Key": main.sender_key("pc")}).status_code == 200
    assert client.post("/drop-pc/send/web" + suffix, content=b"web").status_code == 200
    assert len(list(main.FILES_DIR.glob("*.part"))) == 2
    client.cookies.clear()
    assert client.post("/drop/send/web" + suffix, content=b"web").status_code == 401


@pytest.mark.parametrize("target,prefix", [("ipad", "/drop/api"), ("pc", "/drop/api/pc"), ("phone", "/drop/api/phone")])
def test_downloads_cannot_be_rewritten_by_proxies(pc_client, target, prefix):
    # Cloudflare 会改写 text/html（混淆邮箱），接收端哈希校验会一直失败
    client, _ = pc_client
    token = {"ipad": IPAD, "pc": PC, "phone": {"Authorization": f"Bearer {main.phone_key()}"}}[target]
    for name, mime, expected in [("页面.html", "text/html", "application/octet-stream"),
                                 ("a.xhtml", "application/xhtml+xml", "application/octet-stream"),
                                 ("photo.jpg", "image/jpeg", "image/jpeg")]:
        body = b"<p>someone@example.test</p>"
        assert client.post("/drop/upload", data={"target": target}, files={"files": (name, body, mime)}).status_code == 200
        item = client.get(f"{prefix}/pending", headers=token).json()[-1]
        response = client.get(f"{prefix}/file/{item['id']}", headers=token)
        assert response.content == body
        assert response.headers["content-type"] == expected
        assert "no-transform" in response.headers["cache-control"]
        assert client.post(f"{prefix}/ack/{item['id']}", headers=token).status_code == 200
