const basePath = new URL('.', document.baseURI).pathname.replace(/\/$/, '');

const input = document.querySelector('#files');
const button = document.querySelector('#send');
const selection = document.querySelector('#selection');
const status = document.querySelector('#status');
const form = document.querySelector('#upload-form');
const defaultTarget = document.body.dataset.target || 'ipad';
const isIPad = /iPad/.test(navigator.userAgent) ||
  (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
form.elements.target.value = isIPad ? 'pc' : defaultTarget;

const zone = document.querySelector('.drop-zone');
zone.addEventListener('dragover', event => event.preventDefault());
zone.addEventListener('drop', event => {
  event.preventDefault();
  if (input.disabled || !event.dataTransfer.files.length) return;
  input.files = event.dataTransfer.files;
  input.dispatchEvent(new Event('change'));
});

input.addEventListener('change', () => {
  const files = [...input.files];
  button.disabled = files.length === 0;
  selection.hidden = files.length === 0;
  selection.textContent = files.length ? `${files.length} 个文件，共 ${formatBytes(files.reduce((n, f) => n + f.size, 0))}` : '';
});

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const target = form.elements.target.value;
  const body = new FormData(form);
  for (const control of form.elements) control.disabled = true;
  button.textContent = '上传中…';
  status.textContent = '';
  try {
    const response = await fetch(`${basePath}/upload`, {method: 'POST', body});
    if (response.status === 401) { location.reload(); return; }
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || '上传失败');
    status.textContent = target === 'phone'
      ? `✓ 已上传 ${data.files.length} 个文件，请在手机上打开 EasyDrop 下载`
      : target === 'pc'
      ? `✓ 已上传 ${data.files.length} 个文件，电脑在线后会自动保存`
      : `✓ 已上传 ${data.files.length} 个文件，等待 iPad 接收`;
    status.className = 'status success';
    form.reset();
    form.elements.target.value = target;
    selection.hidden = true;
  } catch (error) {
    status.textContent = error.message;
    status.className = 'status error';
  } finally {
    for (const control of form.elements) control.disabled = false;
    button.textContent = '上传';
    button.disabled = input.files.length === 0;
  }
});

function formatBytes(value) {
  if (value < 1024) return `${value} B`;
  if (value < 1024 ** 2) return `${(value / 1024).toFixed(1)} KB`;
  if (value < 1024 ** 3) return `${(value / 1024 ** 2).toFixed(1)} MB`;
  return `${(value / 1024 ** 3).toFixed(1)} GB`;
}

const list = document.querySelector('#items');
const note = document.querySelector('#inbox-note');
const refresh = document.querySelector('#refresh');
const inbox = basePath + '/inbox';
let previous;

function fileRow(item) {
  const row = document.createElement('div');
  const link = document.createElement('a');
  link.href = inbox + '/' + encodeURIComponent(item.id);
  link.download = item.name;
  link.textContent = item.name;
  const info = document.createElement('small');
  info.textContent = formatBytes(item.size) + ' · ' + new Date(item.created_at * 1000).toLocaleString();
  const download = document.createElement('span');
  download.textContent = '下载';
  link.append(info, download);
  const done = document.createElement('button');
  done.textContent = '已保存';
  done.onclick = async () => {
    if (!confirm('已保存“' + item.name + '”吗？确认后将删除服务器副本。')) return;
    done.disabled = true;
    try {
      const response = await fetch(link.href + '/ack', {method: 'POST'});
      if (!response.ok && response.status !== 404) throw new Error();
      await checkInbox();
    } catch {
      note.textContent = '移除失败，请刷新后重试。';
    } finally {
      done.disabled = false;
    }
  };
  row.append(link, done);
  return row;
}

async function checkInbox() {
  if (refresh.disabled || document.hidden) return;
  refresh.disabled = true;
  try {
    const response = await fetch(inbox, {cache: 'no-store'});
    if (response.status === 401) { location.reload(); return; }
    if (!response.ok) throw new Error();
    const items = await response.json();
    const ids = items.map(item => item.id).join(',');
    if (ids !== previous) {
      list.replaceChildren(...items.map(fileRow));
      document.querySelector('#count').textContent = items.length || '';
      previous = ids;
    }
    note.textContent = items.length ? '下载完成后，点“已保存”移除服务器副本。' : '暂无文件，页面打开时会自动查收。';
  } catch {
    note.textContent = '查收失败，请检查网络后刷新。';
  } finally {
    refresh.disabled = false;
  }
}

refresh.onclick = checkInbox;
document.addEventListener('visibilitychange', checkInbox);
window.addEventListener('pageshow', checkInbox);
setInterval(checkInbox, 5000);
checkInbox();
