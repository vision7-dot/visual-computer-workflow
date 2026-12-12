const $ = id => document.getElementById(id);
const labels = { browser:'浏览器', sheet:'表格', document:'文档与演示', files:'文件管理', cad:'CAD', desktop:'通用桌面' };
const statuses = { idle:'等待任务', running:'进行中', waiting:'等待用户', completed:'已完成', failed:'失败' };
let state;
let connected = false;
let failedLive;
let pauseSending = false;
let reviewedPhase;
let reviewTask;
const buttons = {};
for (const [key, label] of Object.entries(labels)) {
  const button = document.createElement('button');
  button.textContent = label;
  button.onclick = () => { reviewedPhase = undefined; send('view', { board: key }); };
  $('boards').append(button);
  buttons[key] = button;
}
function list(id, items, render = item => document.createTextNode(item)) {
  $(id).replaceChildren(...(items.length ? items : [null]).map((item, index) => {
    const row = document.createElement('li');
    row.append(item === null ? '暂无' : render(item, index));
    return row;
  }));
}
function render() {
  if (!state) return;
  const s = state;
  const phases = s.phases || [];
  const selected = reviewedPhase?.task === s.id ? phases.find(phase => phase.id === reviewedPhase.id) : null;
  const currentPhase = phases.at(-1);
  const original = selected ? selected.frame : s.frames[s.view];
  const stale = !selected && original?.kind === 'screenshot' && currentPhase?.board === s.view &&
    currentPhase.frame?.name !== original.name;
  const liveFailed = original?.kind === 'live' && failedLive === original.url;
  const frame = liveFailed ? original.fallback : original;
  const running = s.status === 'running';
  $('status').dataset.status = s.status;
  $('status').textContent = !connected ? '连接中断' : (statuses[s.status] + (s.paused ? (s.stageStop ? ' · 等待下一阶段' : s.pauseAcknowledged ? ' · 已暂停' : ' · 正在暂停') : ''));
  for (const [key, control] of Object.entries(buttons)) {
    control.setAttribute('aria-pressed', String(key === s.view));
    control.disabled = !connected;
  }
  $('viewTitle').textContent = selected ? '阶段回看 · ' + selected.label : labels[s.view] + '画面';
  $('latestFrame').hidden = !selected;
  $('title').textContent = s.title || '等待任务';
  $('active').textContent = s.id ? '任务所在板块 · ' + labels[s.board] + (s.target ? ' / ' + s.target : '') : '';
  $('step').textContent = s.step;
  $('frame').hidden = frame?.kind !== 'screenshot';
  $('live').hidden = frame?.kind !== 'live';
  const frameUrl = frame?.kind === 'screenshot' ? 'frame/' + frame.name : '';
  if (frameUrl && $('frame').getAttribute('src') !== frameUrl) $('frame').src = frameUrl;
  if (!frameUrl) $('frame').removeAttribute('src');
  const liveUrl = frame?.kind === 'live' ? frame.url : '';
  if (liveUrl && $('live').getAttribute('src') !== liveUrl) $('live').src = liveUrl;
  if (!liveUrl && $('live').hasAttribute('src')) {
    $('live').removeAttribute('src');
    $('live').load();
  }
  $('empty').hidden = Boolean(frame);
  $('empty').textContent = '这个板块暂无画面';
  $('frameInfo').textContent = frame
    ? (frame.kind === 'live' ? '宿主实时源' : '截图 · ' + new Date(frame.at).toLocaleString('zh-CN'))
    : (liveFailed ? '宿主实时源不可播放' : '画面不可用');
  if (stale) $('frameInfo').textContent += ' · 当前阶段尚未更新';
  $('frameTarget').textContent = frame ? '画面来源 · ' + frame.target : '';
  const review = s.review;
  $('reviewBox').hidden = !review;
  if (review && reviewTask !== s.id) {
    reviewTask = s.id;
    $('reviewFile').replaceChildren(...review.options.map(({ label }, index) => new Option(label, index)));
  }
  if (review) {
    if (review.selected !== null) $('reviewFile').selectedIndex = review.selected;
    $('reviewFile').disabled = !connected || !running || pauseSending || review.selected !== null;
    list('reviewDetails', review.options[$('reviewFile').selectedIndex]?.details || []);
  }
  $('pause').disabled = !connected || !running || pauseSending || s.takeover !== 'none';
  $('pause').textContent = s.stageStop ? '继续下一阶段' : s.paused ? '继续' : '暂停';
  $('stageControl').hidden = !s.stageSupported;
  $('stageMode').checked = Boolean(s.stageMode);
  $('stageMode').disabled = !connected || !running;
  $('handoff').disabled = !connected || !running || s.handoff === 'none' || s.takeover !== 'none';
  const handoffText = s.takeover === 'manual' ? '按宿主提示操作并交回控制权。'
    : s.takeover === 'requested' ? '已请求接管，等待 AI 在检查点调用宿主。'
    : s.handoff !== 'none' && running ? '接管通过当前应用的宿主交接。' : '当前步骤的宿主接管不可用。';
  $('controlInfo').textContent = (review?.selected === null ? '确认文件后继续。' : s.stageMode ? '每阶段完成后停下，等你继续。' : '暂停在下一操作检查点生效。') + handoffText;
  $('captureBox').hidden = !s.id || s.view !== s.board || !s.target;
  $('recoveryBox').hidden = !s.recovery;
  $('recovery').textContent = s.recovery ? s.recovery.cursor + ' · ' + new Date(s.recovery.at).toLocaleString('zh-CN') : '';
  $('phaseBox').hidden = !phases.length;
  list('phases', [...phases].reverse(), phase => {
    const label = new Date(phase.at).toLocaleTimeString('zh-CN') + ' · ' + labels[phase.board] + ' · ' + phase.label;
    if (!phase.frame || !phase.id) return document.createTextNode(label + ' · 无截图');
    const button = document.createElement('button');
    button.textContent = label;
    button.setAttribute('aria-pressed', String(selected?.id === phase.id));
    button.onclick = () => { reviewedPhase = { task: s.id, id: phase.id }; render(); };
    return button;
  });
  list('confirmed', s.confirmed);
  list('pending', s.pending);
  $('fileBox').hidden = !s.files.length;
  list('files', s.files);
  list('results', s.results, (result, index) => {
    const link = document.createElement('a');
    link.textContent = result.label;
    link.href = result.url || ('result/' + index + '?task=' + encodeURIComponent(s.id) + '&rev=' + s.resultsRevision);
    if (result.url) { link.target = '_blank'; link.rel = 'noopener noreferrer'; }
    return link;
  });
}
function accept(next) {
  if (!state || next.revision > state.revision || (!connected && next.revision === state.revision)) {
    state = next;
    connected = true;
    render();
  }
}
const events = new EventSource('events');
events.onmessage = event => accept(JSON.parse(event.data));
events.onerror = () => {
  connected = false;
  render();
  $('status').textContent = '连接中断，正在重连';
};
async function send(event, data = {}) {
  try {
    const response = await fetch('ui/' + event, {
      method:'POST', headers:{ 'content-type':'application/json', 'x-panel':'1' }, body:JSON.stringify({ ...data, task:state?.id }),
      signal:AbortSignal.timeout(15000)
    });
    const next = await response.json();
    if (!response.ok) throw new Error(next.error);
    accept(next);
    $('error').textContent = '';
    return true;
  } catch (error) {
    $('error').textContent = error.message;
    return false;
  }
}
$('latestFrame').onclick = () => { reviewedPhase = undefined; render(); };
$('reviewFile').onchange = render;
$('pause').onclick = async () => {
  const command = state.paused ? 'resume' : 'pause';
  pauseSending = true;
  render();
  try {
    const selection = state.review?.selected === null ? $('reviewFile').selectedIndex : undefined;
    await send(command, { selection });
  } finally {
    pauseSending = false;
    render();
  }
};
$('stageMode').onchange = async () => {
  if (!await send('stage-mode', { enabled: $('stageMode').checked })) render();
};
$('handoff').onclick = () => send('takeover');
$('publish').onclick = async () => {
  if (await send('capture', { board:state.board, target:state.target, image:$('capture').value.trim() })) {
    $('capture').value = '';
    $('captureBox').open = false;
  }
};
$('live').addEventListener('error', () => {
  $('frameInfo').textContent = '宿主实时源不可播放';
});

