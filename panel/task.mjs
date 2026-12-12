import http from 'node:http';
import { createHash, randomUUID, timingSafeEqual } from 'node:crypto';
import { createReadStream } from 'node:fs';
import { readFile, writeFile, mkdir, rename, realpath, stat } from 'node:fs/promises';
import { resolve, basename, relative, isAbsolute } from 'node:path';
import { stdin } from 'node:process';
import { setTimeout as delay } from 'node:timers/promises';

const [command, directory, ...args] = process.argv.slice(2);
if (!command || !directory) {
  console.error('Usage: node task.mjs serve|read|start|update|view|switch|capture|checkpoint|stage-finished|save-point|recover <session-dir> [argument]');
  process.exit(2);
}
const root = resolve(directory);
const sessionFile = resolve(root, 'connection.json');
const stateFile = resolve(root, 'state.json');
const boards = ['browser', 'sheet', 'document', 'files', 'cad', 'desktop'];
const statuses = ['running', 'waiting', 'completed', 'failed'];
const capabilities = ['none', 'browser', 'desktop'];
const flags = ['none', 'requested', 'manual'];
const fresh = () => ({
  id: null, title: '', status: 'idle', board: 'browser', view: 'browser',
  target: '', step: '', confirmed: [], pending: [], files: [], results: [], resultsRevision: 0,
  review: null, frames: {}, phases: [], recovery: null, stageSupported: false, stageMode: false, stageStop: false, paused: false, pauseRequest: null, pauseAcknowledged: false, takeover: 'none', handoff: 'none', revision: 0
});
const own = (object, key) => Object.hasOwn(object, key);
function requireThat(ok, message) {
  if (!ok) throw new Error(message);
}
const isText = value => typeof value === 'string' && value.length <= 4000;
const textList = value => Array.isArray(value) && value.length <= 200 && value.every(isText);
const now = () => new Date().toISOString();

async function bytes(stream, limit = 16 * 1024 * 1024) {
  const chunks = [];
  let size = 0;
  for await (const chunk of stream) {
    size += chunk.length;
    requireThat(size <= limit, 'Request too large');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

if (command !== 'serve') {
  const connection = JSON.parse(await readFile(sessionFile, 'utf8'));
  if (['checkpoint', 'stage-finished'].includes(command)) {
    const task = args[0];
    requireThat(task, 'Task ID required');
    async function call(route, payload) {
      const response = await fetch(connection.url + route, {
        method: payload ? 'POST' : 'GET',
        headers: { 'content-type': 'application/json', authorization: 'Bearer ' + connection.token },
        body: payload ? JSON.stringify(payload) : undefined,
        signal: AbortSignal.timeout(5000)
      });
      const result = await response.json();
      requireThat(response.ok, result.error);
      return result;
    }
    if (command === 'stage-finished') await call('agent/stage-finished', { task });
    let acknowledged;
    while (true) {
      const state = await call('state');
      requireThat(state.id === task && state.status === 'running', 'Task changed or stopped.');
      if (state.takeover !== 'none') {
        console.error('Takeover requested. Stop host actions and use the supported handoff.');
        process.exit(3);
      }
      if (!state.paused) break;
      if (state.pauseRequest && state.pauseRequest !== acknowledged) {
        await call('agent/pause-ack', { task, request: state.pauseRequest });
        acknowledged = state.pauseRequest;
      }
      await delay(150);
    }
    process.exit(0);
  }
  let data;
  if (['start', 'update', 'live', 'save-point', 'recover'].includes(command)) {
    data = JSON.parse((await bytes(stdin)).toString().replace(/^\uFEFF/, ''));
  }
  if (['view', 'switch'].includes(command)) data = { board: args[0] };
  if (command === 'capture') {
    data = { board: args[0], image: (await readFile(args[1])).toString('base64'), target: args[2] };
  }
  const response = await fetch(connection.url + (command === 'read' ? 'state' : 'agent/' + command), {
    method: command === 'read' ? 'GET' : 'POST',
    headers: { 'content-type': 'application/json', authorization: 'Bearer ' + connection.token },
    body: command === 'read' ? undefined : JSON.stringify(data ?? {})
  });
  console.log(await response.text());
  if (!response.ok) process.exitCode = 1;
} else {
  await mkdir(root, { recursive: true });
  const scope = await realpath(resolve(args[0] || root));
  let state;
  try {
    state = JSON.parse(await readFile(stateFile, 'utf8'));
  } catch (error) {
    if (error.code !== 'ENOENT') throw error;
    state = fresh();
  }
  state = { ...fresh(), ...state, pauseRequest: null, pauseAcknowledged: false };
  if (state.status === 'running') {
    state.paused = false;
    state.stageStop = false;
    state.status = 'waiting';
    state.step = '服务已重启。请回读实际窗口和任务结果后继续。';
    state.handoff = 'none';
    state.takeover = 'none';
  }
  const route = '/' + randomUUID() + '/';
  const token = randomUUID();
  const index = await readFile(new URL('./index.html', import.meta.url));
  const browserScript = await readFile(new URL('./panel.js', import.meta.url));
  const listeners = new Set();
  const eventData = () => 'data: ' + JSON.stringify(state) + '\n\n';
  let queue = Promise.resolve();
  function change(action) {
    const next = queue.then(async () => {
      const draft = structuredClone(state);
      const result = await action(draft) ?? draft;
      result.revision = state.revision + 1;
      result.updated = now();
      await writeFile(stateFile + '.tmp', JSON.stringify(result, null, 2));
      await rename(stateFile + '.tmp', stateFile);
      state = result;
      if (listeners.size) {
        const message = eventData();
        for (const listener of listeners) {
          if (!listener.write(message)) listener.destroy();
        }
      }
      return result;
    });
    queue = next.catch(() => {});
    return next;
  }
  async function localFile(path, allowedRoot = scope) {
    requireThat(isText(path) && isAbsolute(path), 'Use an absolute file path');
    const file = await realpath(path);
    const rel = relative(allowedRoot, file);
    requireThat(rel !== '..' && !rel.startsWith('..' + (process.platform === 'win32' ? '\\' : '/')) &&
      !isAbsolute(rel) && (await stat(file)).isFile(), 'File is outside the configured scope');
    return file;
  }
  async function fingerprint(path) {
    const file = await localFile(path, await realpath(root));
    const hash = createHash('sha256');
    for await (const chunk of createReadStream(file)) hash.update(chunk);
    return { path: file, sha256: hash.digest('hex') };
  }
  async function mutate(event, body, agent) {
    requireThat(body && typeof body === 'object' && !Array.isArray(body), 'Expected an object');
    return change(async draft => {
      if (event === 'view' || event === 'switch') {
        requireThat(boards.includes(body.board), 'Unknown board');
        draft.view = body.board;
        if (event === 'switch') {
          requireThat(draft.id && !statuses.slice(2).includes(draft.status), 'No active task');
          if (draft.board !== body.board) {
            draft.board = body.board;
            draft.target = '';
            draft.handoff = 'none';
          }
        }
        return;
      }
      if (event === 'start') {
        requireThat(!draft.id || statuses.slice(2).includes(draft.status), 'An active task already exists');
        requireThat(isText(body.title) && body.title.trim() && boards.includes(body.board), 'Title and board are required');
        draft = { ...fresh(), id: randomUUID(), title: body.title, board: body.board, view: body.board, status: 'running' };
      }
      requireThat(draft.id, 'No task');
      if (agent && body.task !== undefined) requireThat(body.task === draft.id, 'Task changed. Try again.');
      if (!agent) {
        requireThat(body.task === draft.id, 'Task changed. Try again.');
        if (event === 'capture') {
          requireThat(body.board === draft.board && body.target === draft.target, 'Target changed. Refresh the capture.');
        }
      }
      if (event === 'save-point') {
        requireThat(agent && body.task === draft.id && draft.status === 'running', 'No active recovery task');
        requireThat(isText(body.cursor) && body.cursor.trim(), 'Verified checkpoint cursor required');
        const saved = await fingerprint(body.path);
        draft.recovery = { ...saved, cursor: body.cursor, board: draft.board, target: draft.target, at: now() };
        return;
      }
      if (event === 'recover') {
        requireThat(agent && body.task === draft.id && draft.status === 'waiting' && draft.takeover === 'none' && draft.recovery, 'No saved point to recover');
        requireThat(isText(body.verified) && body.verified.trim(), 'Host verification required');
        const saved = await fingerprint(draft.recovery.path);
        requireThat(saved.sha256 === draft.recovery.sha256, 'Saved copy changed since checkpoint');
        draft.status = 'running';
        draft.board = draft.recovery.board;
        draft.view = draft.board;
        draft.target = draft.recovery.target ?? '';
        draft.step = '已核对恢复点，等待继续';
        draft.confirmed = [...draft.confirmed.slice(-199), body.verified];
        draft.paused = true;
        draft.pauseRequest = randomUUID();
        draft.pauseAcknowledged = true;
        draft.stageStop = false;
        return;
      }
      if (event === 'stage-mode') {
        requireThat(draft.stageSupported && draft.status === 'running' && typeof body.enabled === 'boolean', 'Stage mode unavailable');
        draft.stageMode = body.enabled;
        return;
      }
      if (event === 'stage-finished') {
        requireThat(agent && body.task === draft.id && draft.stageSupported && draft.status === 'running', 'Stage checkpoint unavailable');
        if (draft.stageMode && draft.takeover === 'none' && !draft.paused) {
          draft.paused = true;
          draft.stageStop = true;
          draft.pauseRequest = randomUUID();
          draft.pauseAcknowledged = true;
        }
        return;
      }
      if (event === 'pause' || event === 'resume') {
        requireThat(draft.status === 'running' && draft.takeover === 'none', 'Pause unavailable');
        if (event === 'resume' && draft.paused && draft.review?.selected === null) {
          requireThat(Number.isInteger(body.selection) && body.selection >= 0 &&
            body.selection < draft.review.options.length, 'Select a file for review');
          draft.review.selected = body.selection;
        }
        if (draft.paused !== (event === 'pause')) {
          draft.paused = event === 'pause';
          draft.pauseRequest = draft.paused ? randomUUID() : null;
          draft.pauseAcknowledged = false;
          draft.stageStop = false;
        }
        return;
      }
      if (event === 'pause-ack') {
        requireThat(agent && body.task === draft.id, 'Task changed. Try again.');
        if (draft.paused && draft.pauseRequest === body.request) draft.pauseAcknowledged = true;
        return;
      }
      if (event === 'takeover') {
        requireThat(draft.handoff !== 'none' && draft.status === 'running' && draft.takeover === 'none', 'Takeover unavailable');
        draft.takeover = 'requested';
        return;
      }
      if (event === 'live') {
        requireThat(agent && boards.includes(body.board) && isText(body.target) && body.target.trim(), 'Board and source are required');
        if (!body.url) {
          if (draft.frames[body.board]?.kind === 'live') draft.frames[body.board] = draft.frames[body.board].fallback ?? null;
          return;
        }
        const source = new URL(body.url);
        requireThat((source.protocol === 'https:' || (source.protocol === 'http:' && source.hostname === '127.0.0.1')) &&
          !source.username && !source.password, 'Use a trusted HTTPS or loopback media source');
        const previous = draft.frames[body.board];
        draft.frames[body.board] = {
          kind: 'live', url: source.href, target: body.target, at: now(),
          fallback: previous?.kind === 'live' ? previous.fallback : previous ?? null
        };
        return;
      }
      if (event === 'capture') {
        const board = body.board || draft.board;
        requireThat(boards.includes(board) && isText(body.target) && body.target.trim(), 'Board and screenshot target are required');
        const image = Buffer.from(typeof body.image === 'string' ? body.image : '', 'base64');
        const mime = image.subarray(0, 3).equals(Buffer.from([255, 216, 255])) ? 'image/jpeg'
          : image.subarray(0, 8).equals(Buffer.from([137, 80, 78, 71, 13, 10, 26, 10])) ? 'image/png' : '';
        requireThat(mime && image.length <= 9 * 1024 * 1024, 'Expected a JPEG or PNG up to 9 MiB');
        const name = draft.id + '-' + board + '-' + randomUUID() + (mime === 'image/jpeg' ? '.jpg' : '.png');
        await writeFile(resolve(root, name), image);

        const frame = { kind: 'screenshot', name, mime, target: body.target, at: now() };
        if (draft.frames[board]?.kind === 'live') draft.frames[board].fallback = frame;
        else draft.frames[board] = frame;
        const phase = draft.phases.at(-1);
        if (phase?.board === board && board === draft.board && body.target === draft.target) {
          phase.frame = frame;
        }
        // Old captures are left in the session directory for explicit archival.
        return;
      }
      requireThat(agent && ['start', 'update'].includes(event), 'Unknown command');
      if (event === 'start' && body.stageSupported === true) {
        draft.stageSupported = true;
        draft.stageMode = body.stageMode === true;
      }
      for (const key of ['target', 'step']) {
        if (own(body, key)) { requireThat(isText(body[key]), 'Invalid ' + key); draft[key] = body[key]; }
      }
      for (const key of ['confirmed', 'pending', 'files']) {
        if (own(body, key)) { requireThat(textList(body[key]), 'Invalid ' + key); draft[key] = body[key]; }
      }
      if (own(body, 'review')) {
        const options = body.review?.options;
        requireThat(event === 'update' && draft.stageSupported && draft.status === 'running' &&
          !draft.review && Array.isArray(options) && options.length > 0 && options.length <= 20 &&
          options.every(option => option && isText(option.label) && textList(option.details)), 'Invalid review');
        draft.review = { options: options.map(({ label, details }) => ({ label, details })), selected: null };
        draft.paused = true;
        draft.stageStop = true;
        draft.pauseRequest = randomUUID();
        draft.pauseAcknowledged = true;
      }
      if (own(body, 'phase')) {
        requireThat(isText(body.phase) && body.phase.trim(), 'Invalid phase');
        const previous = draft.phases.at(-1);
        if (previous?.label !== body.phase || previous.board !== draft.board) {
          draft.phases = [...draft.phases.slice(-9), { id: randomUUID(), label: body.phase, board: draft.board, at: now() }];
        }
      }
      if (own(body, 'status')) {
        requireThat(statuses.includes(body.status) && (event !== 'start' || body.status === 'running'), 'Invalid status');
        draft.status = body.status;
      }
      if (own(body, 'handoff')) {
        requireThat(capabilities.includes(body.handoff), 'Invalid handoff');
        draft.handoff = body.handoff;
      }
      if (own(body, 'takeover')) {
        requireThat(flags.includes(body.takeover) && body.takeover !== 'requested', 'Invalid takeover state');
        draft.takeover = body.takeover;
      }
      if (own(body, 'results')) {
        draft.resultsRevision += 1;
        requireThat(Array.isArray(body.results) && body.results.length <= 100, 'Invalid results');
        draft.results = await Promise.all(body.results.map(async result => {
          requireThat(result && isText(result.label) && result.label.trim(), 'Result label required');
          if (result.path) return { label: result.label, path: await localFile(result.path) };
          requireThat(isText(result.url), 'Result URL required');
          const url = new URL(result.url);
          requireThat(['http:', 'https:'].includes(url.protocol) && !url.username && !url.password, 'Invalid result URL');
          return { label: result.label, url: url.href };
        }));
      }
      if (draft.status !== 'running') {
        draft.paused = false;
        draft.pauseRequest = null;
        draft.pauseAcknowledged = false;
        draft.stageStop = false;
      }
      if (statuses.slice(2).includes(draft.status)) {
        draft.handoff = 'none';
        draft.takeover = 'none';
      }
      return draft;
    });
  }
  const server = http.createServer(async (req, res) => {
    res.setHeader('Cache-Control', 'no-store');
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'no-referrer');
    res.setHeader('Content-Security-Policy', "default-src 'self'; style-src 'unsafe-inline'; media-src 'self' https: http://127.0.0.1:*; frame-ancestors 'none'; base-uri 'none'; form-action 'self'");
    const send = (code, mime, body) => {
      res.writeHead(code, { 'Content-Type': mime });
      res.end(body);
    };
    const json = (code, body) => send(code, 'application/json; charset=utf-8', JSON.stringify(body));
    try {
      const origin = 'http://127.0.0.1:' + server.address().port;
      requireThat(req.headers.host === '127.0.0.1:' + server.address().port, 'Unexpected host');
      const url = new URL(req.url, origin);
      if (!url.pathname.startsWith(route)) return json(404, { error: 'Not found' });
      const path = url.pathname.slice(route.length);
      if (req.method === 'GET') {
        if (!path) return send(200, 'text/html; charset=utf-8', index);
        if (path === 'panel.js') return send(200, 'text/javascript; charset=utf-8', browserScript);
        if (path === 'state') return json(200, state);
        if (path === 'events') {
          res.writeHead(200, { 'Content-Type': 'text/event-stream; charset=utf-8' });
          listeners.add(res);
          res.on('close', () => listeners.delete(res));
          if (!res.write(eventData())) res.destroy();
          return;
        }
        if (path.startsWith('frame/')) {
          const name = path.slice(6);
          // A new frame can arrive while the browser is still fetching the previous one.
          if (state.id && name.startsWith(state.id + '-') &&
              /^[a-f0-9-]+-(browser|sheet|document|files|cad|desktop)-[a-f0-9-]+\.(jpg|png)$/.test(name)) {
            return send(200, name.endsWith('.jpg') ? 'image/jpeg' : 'image/png', await readFile(resolve(root, name)));
          }
        }
        if (/^result\/\d+$/.test(path)) {
          requireThat(url.searchParams.get('task') === state.id && Number(url.searchParams.get('rev')) === state.resultsRevision, 'Result changed. Reopen the current link.');
          const result = state.results[Number(path.slice(7))];
          if (result?.path) {
            const file = await localFile(result.path);
            res.setHeader('Content-Disposition', "attachment; filename*=UTF-8''" + encodeURIComponent(basename(file)));
            return send(200, 'application/octet-stream', await readFile(file));
          }
        }
      }
      if (req.method === 'POST') {
        const agent = path.startsWith('agent/');
        const event = path.slice(agent ? 6 : 3);
        const provided = Buffer.from(req.headers.authorization || '');
        const expected = Buffer.from('Bearer ' + token);
        requireThat(agent ? provided.length === expected.length && timingSafeEqual(provided, expected)
          : path.startsWith('ui/') && req.headers.origin === origin && req.headers['x-panel'] === '1' &&
          ['view', 'pause', 'resume', 'takeover', 'capture', 'stage-mode'].includes(event), 'Unauthorized');
        const input = JSON.parse((await bytes(req)).toString());
        return json(200, await mutate(event, input, agent));
      }
      json(404, { error: 'Not found' });
    } catch (error) {
      json(400, { error: error.message });
    }
  });
  const heartbeat = setInterval(() => {
    for (const listener of listeners) if (!listener.write(': heartbeat\n\n')) listener.destroy();
  }, 10000);
  heartbeat.unref();
  await change(draft => draft);
  await new Promise((done, fail) => {
    server.once('error', fail);
    server.listen(0, '127.0.0.1', done);
  });
  const url = 'http://127.0.0.1:' + server.address().port + route;
  await writeFile(sessionFile, JSON.stringify({ url, token }));
  console.log(url);
}

