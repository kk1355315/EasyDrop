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

async function sendFiles(target, files, formData) {
  const block = 4 * 1024 ** 2;
  if (files.reduce((n, file) => n + file.size, 0) <= block) {
    const response = await fetch(basePath + '/upload', {method: 'POST', body: formData});
    if (response.status === 401) location.reload();
    if (!response.ok) throw new Error((await response.json()).detail || '上传失败');
    return;
  }
  const id = crypto.randomUUID();
  const boundary = '----EasyDrop' + id;
  const parts = [];
  for (const file of files) {
    const name = file.name.replace(/["\r\n]/g, "'");
    parts.push('--' + boundary + '\r\nContent-Disposition: form-data; name="files"; filename="' +
      name + '"\r\nContent-Type: ' + (file.type || 'application/octet-stream') + '\r\n\r\n', file, '\r\n');
  }
  parts.push('--' + boundary + '--\r\n');
  // Some WebKit versions lose the trailing delimiter when slicing a composite Blob.
  // Read each original File range independently, keeping only active chunks in memory.
  let size = 0;
  const ranges = parts.map(part => {
    const blob = typeof part === 'string' ? new Blob([part]) : part;
    const start = size;
    size += blob.size;
    return {start, end: size, blob};
  });
  async function readChunk(start) {
    const end = Math.min(start + block, size);
    const bytes = new Uint8Array(end - start);
    for (const range of ranges) {
      if (range.end <= start) continue;
      if (range.start >= end) break;
      const from = Math.max(start, range.start);
      const piece = range.blob.slice(from - range.start, Math.min(end, range.end) - range.start);
      bytes.set(new Uint8Array(await piece.arrayBuffer()), from - start);
    }
    return bytes;
  }
  const url = basePath + '/send/web/' + target + '/chunks/' + id + '?parallel=true&offset=';
  const controller = new AbortController();
  async function post(suffix, data) {
    for (let attempt = 0; ; attempt++) {
      let response;
      try {
        response = await fetch(url + suffix, {method: 'POST', body: data, signal: controller.signal});
      } catch (e) {
        if (controller.signal.aborted || attempt === 3) throw e;
      }
      if (response && response.ok) return;
      if (response && response.status === 401) location.reload();
      if (response && (attempt === 3 || (response.status < 500 && ![408, 429].includes(response.status)))) {
        const error = await response.json().catch(() => ({}));
        throw new Error(error.detail || '上传失败 ' + response.status);
      }
      await new Promise(resolve => setTimeout(resolve, 1000 * 2 ** attempt));
    }
  }
  let next = 0, sent = 0;
  async function worker() {
    while (next < size && !controller.signal.aborted) {
      const start = next;
      next += block;
      const chunk = await readChunk(start);
      await post(start, chunk);
      sent += chunk.length;
      button.textContent = '上传中 ' + Math.floor(100 * sent / size) + '%';
    }
  }
  try {
    await Promise.all(Array.from({length: 4}, worker));
    button.textContent = '确认接收中…';
    await post(size + '&count=' + files.length, null);
  } finally {
    controller.abort();
  }
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  const target = form.elements.target.value;
  const body = new FormData(form);
  const files = [...input.files];
  for (const control of form.elements) control.disabled = true;
  button.textContent = '上传中…';
  status.textContent = '';
  try {
    await sendFiles(target, files, body);
    status.textContent = target === 'phone'
      ? `✓ 已上传 ${files.length} 个文件，请在手机上打开 EasyDrop 下载`
      : target === 'pc'
      ? `✓ 已上传 ${files.length} 个文件，电脑在线后会自动保存`
      : `✓ 已上传 ${files.length} 个文件，等待 iPad 接收`;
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
