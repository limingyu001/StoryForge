import array
import base64
import hashlib
import io
import json
import math
import os
import re
import sys
import time
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

LOG_PATH = os.path.join(os.environ.get('TEMP', '.'), 'sf_mock_cloud.log')
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8089
#: Optional artificial latency per request (seconds) for foreground-service / interruption tests.
MOCK_DELAY = float(os.environ.get('SF_MOCK_DELAY', '0') or '0')
#: Cached base64 WAV payloads for mock MiMo TTS responses (keyed by duration).
TTS_CACHE = {}


def log(entry):
    try:
        with open(LOG_PATH, 'a', encoding='utf-8') as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + '\n')
    except OSError:
        pass


def mock_tts_wav_base64():
    """Deterministic 48 kHz 16-bit mono PCM WAV (440 Hz sine, amplitude ~0.3) for mock TTS."""
    raw_seconds = os.environ.get('SF_MOCK_TTS_SECONDS', '1.0') or '1.0'
    try:
        seconds = max(0.05, min(float(raw_seconds), 10.0))
    except ValueError:
        seconds = 1.0
    cache_key = round(seconds, 3)
    cached = TTS_CACHE.get(cache_key)
    if cached is not None:
        return cached
    sample_rate = 48000
    frames = max(1, int(sample_rate * seconds))
    amplitude = 0.3 * 32767.0
    samples = array.array(
        'h',
        (int(round(amplitude * math.sin(2.0 * math.pi * 440.0 * index / sample_rate))) for index in range(frames)),
    )
    if sys.byteorder != 'little':
        samples.byteswap()
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(sample_rate)
        writer.writeframes(samples.tobytes())
    encoded = base64.b64encode(buffer.getvalue()).decode('ascii')
    TTS_CACHE[cache_key] = encoded
    return encoded


def tts_response(body):
    return {
        'id': 'mock-tts-1',
        'object': 'chat.completion',
        'created': int(time.time()),
        'model': body.get('model', 'mock-tts'),
        'choices': [{
            'index': 0,
            'message': {
                'role': 'assistant',
                'content': '',
                'audio': {'data': mock_tts_wav_base64()},
            },
            'finish_reason': 'stop',
        }],
    }


def deterministic_vector(text):
    seed = hashlib.sha256(text.encode('utf-8')).digest()
    values = []
    counter = 0
    while len(values) < 1024:
        block = hashlib.sha256(seed + counter.to_bytes(4, 'big')).digest()
        for byte in block:
            values.append((byte / 127.5) - 1.0)
        counter += 1
    values = values[:1024]
    norm = math.sqrt(sum(v * v for v in values))
    return [v / norm for v in values]


def image_analysis_response():
    return {
        'title': '模拟图片：彩色测试图',
        'one_line_summary': '一张包含彩色测试图案的模拟图片',
        'summary': '这是一张用于验证图片分析链路的合成测试图，画面包含彩色渐变与几何图案。',
        'content_type': '测试图',
        'tone': ['明亮', '规整'],
        'keywords': ['测试', '色块', '图案'],
        'main_subjects': [{'name': '测试图案', 'description': '彩色方框'}],
        'locations': [{'name': '纯色背景', 'description': '模拟场景'}],
    }


def frame_description(fid, ms, index):
    return '画面中的测试图案，时间 %s 毫秒，变化序号 %d，颜色与构图略有不同。' % (ms, index)


def segment_summary(text):
    span_match = re.search(r'镜头区间为 (\d+)–(\d+) ms', text)
    seg_start = int(span_match.group(1)) if span_match else 0
    seg_end = int(span_match.group(2)) if span_match else 10 ** 9
    pattern = re.compile(r'\[(f\d+) (\d+) ms reason=(\w+)(?: signal=([^\s\]]+))?[^\]]*\] (.*)')
    frames = {}
    signal_frames = {}
    for match in pattern.finditer(text):
        fid, ms, reason, signal, desc = match.groups()
        frames[fid] = (int(ms), desc)
        if reason == 'change' and signal:
            signal_frames.setdefault(signal, []).append(fid)
    changes = []
    for signal, ids in sorted(signal_frames.items()):
        unique = sorted(set(ids), key=lambda fid: frames[fid][0])
        if len(unique) < 2:
            continue
        times = sorted(set(frames[fid][0] for fid in unique))
        if len(times) < 2:
            continue
        start_ms = times[0]
        end_ms = times[-1]
        if end_ms - start_ms < 1000:
            end_ms = start_ms + 1000
        if start_ms < seg_start or end_ms > seg_end:
            continue
        descriptions = [frames[fid][1] for fid in unique]
        if len(set(descriptions)) < 2:
            continue
        changes.append({
            'start_ms': start_ms,
            'end_ms': end_ms,
            'frame_ids': unique,
            'description': '画面主体发生明显变化',
            'confidence': 0.92,
        })
    return {'summary': '镜头按时间推进，测试图案保持清晰，末尾出现可见的画面变化。', 'changes': changes}


def aggregation_response(payload):
    scenes = payload.get('scenes') or []
    scene_ids = []
    changes = []
    utterances = []
    for scene in scenes:
        if not isinstance(scene, dict):
            continue
        sid = scene.get('scene_id')
        if isinstance(sid, str) and sid not in scene_ids:
            scene_ids.append(sid)
        for change in scene.get('changes') or []:
            cid = change.get('change_id') if isinstance(change, dict) else None
            if isinstance(cid, str) and cid not in changes:
                changes.append(cid)
        for utterance in scene.get('utterances') or []:
            uid = utterance.get('utterance_id') if isinstance(utterance, dict) else None
            if isinstance(uid, str) and uid not in utterances:
                utterances.append(uid)
    meta = payload.get('meta') or {}
    duration = meta.get('duration_ms')
    if not isinstance(duration, int):
        duration = 20000
    first_scene = next((s for s in scenes if isinstance(s, dict) and s.get('scene_id') in scene_ids), None)
    first_span = (first_scene or {}).get('span') if isinstance(first_scene, dict) else None
    if not isinstance(first_span, dict):
        first_span = {'start_ms': 0, 'end_ms': min(duration, 2000)}
    local_scenes = payload.get('local_scenes')
    local_key_moments = payload.get('candidate_key_moments')
    if isinstance(local_scenes, list) and local_scenes and not scene_ids:
        scene_ids = [s.get('scene_id') for s in local_scenes if isinstance(s, dict) and isinstance(s.get('scene_id'), str)]
    if not scene_ids:
        scene_ids = ['scene_0001']
    moments = []
    if isinstance(local_key_moments, list) and local_key_moments:
        moments = [m for m in local_key_moments if isinstance(m, dict)]
    if not moments:
        moments = [{
            'title': '开场瞬间',
            'description': '画面在开场阶段出现清晰的主体变化。',
            'reason': 'visual_change',
            'start_ms': int(first_span.get('start_ms', 0)),
            'end_ms': int(first_span.get('end_ms', min(duration, 2000))),
            'scene_id': scene_ids[0],
            'modalities': ['visual'],
        }]
    response = {
        'overall': {
            'title': '模拟分析：海边与厨房',
            'one_line_summary': '测试视频的整体模拟分析结果',
            'summary': '这段测试视频由多段测试图案组成，并配有合成语音。画面与语音共同构成完整的可分析素材，用于验证本地抽帧、语音识别、云端模型与本地检索链路。',
            'content_type': 'vlog',
            'tone': ['温暖', '平静'],
            'narrative_structure': [{'name': '全片', 'start_ms': 0, 'end_ms': duration, 'description': '从测试图案到语音叙述的完整过程'}],
            'main_subjects': [{'name': '测试主体', 'description': '视频中的主要画面内容', 'scene_ids': scene_ids[:1]}],
            'locations': [{'name': '模拟场景', 'scene_ids': scene_ids[:1]}],
            'keywords': ['测试', '模拟', '语音', '画面'],
            'cross_modal_insights': ['旁白内容与画面段落同步推进'],
            'evidence': {
                'scene_ids': scene_ids,
                'change_ids': changes[:4],
                'audio_event_ids': [],
                'utterance_ids': utterances[:4],
            },
            'editing_suggestions': [{
                'start_ms': 0,
                'end_ms': min(duration, 2000),
                'suggestion': '保留开场画面作为引入',
                'reason': '第一段画面变化清晰',
            }],
        },
        'scenes': [
            {
                'scene_id': sid,
                'summary': '场景 %s 的模拟摘要，画面与声音按时间展开。' % sid,
                'tags': ['测试', '模拟'],
                'narrative_role': '开场' if index == 0 else '发展',
                'cross_modal': ['旁白与画面配合'],
                'highlight': index == 0,
            }
            for index, sid in enumerate(scene_ids)
        ],
        'key_moments': moments[:4],
        'facets': {
            'people': [{'name': '测试主体', 'scene_ids': scene_ids[:1]}],
            'places': [{'name': '模拟场景', 'scene_ids': scene_ids[:1]}],
            'objects': [],
            'actions': [],
            'emotions': [],
            'topics': [{'name': '测试', 'scene_ids': []}],
        },
    }
    return response


def _msg_text(message):
    content = message.get('content')
    if isinstance(content, list):
        return '\n'.join(str(p.get('text', '')) for p in content if isinstance(p, dict) and isinstance(p.get('text'), str))
    return str(content or '')


def _agent_messages(messages):
    return [(str(m.get('role') or ''), _msg_text(m)) for m in messages if isinstance(m, dict)]


def _section_json(text, name):
    marker = '[' + name + ']\n'
    index = text.find(marker)
    if index < 0:
        return None
    start = index + len(marker)
    end = text.find('\n\n[', start)
    raw = text[start:] if end < 0 else text[start:end]
    try:
        return json.loads(raw.strip())
    except Exception:
        return None


def _first_user_text(msgs):
    for role, text in msgs:
        if role == 'user' and '[用户消息]' in text:
            match = re.search(r'\[用户消息\]\n(.*?)\n\n', text, re.S)
            if match:
                return match.group(1).strip()
    return ''


def _initial_context(msgs):
    for role, text in msgs:
        if role == 'user' and ('[用户消息]' in text or '[STAGE]' in text):
            return text
    return ''


def _tool_results(msgs):
    return [text for role, text in msgs if role == 'user' and text.startswith('[工具结果]')]


def _find_asset(result_text):
    match = re.search(r'"asset_id":\s*"(ast_[a-f0-9]{12})"', result_text)
    asset_id = match.group(1) if match else ''
    duration_match = re.search(r'"duration_ms":\s*(\d+)', result_text)
    duration = int(duration_match.group(1)) if duration_match else 0
    return asset_id, duration


def _ready_assets(context_text):
    timeline = _section_json(context_text, 'CURRENT_TIMELINE')
    assets = []
    if isinstance(timeline, dict):
        for asset in timeline.get('assets') or []:
            if isinstance(asset, dict) and asset.get('analysis_status') == 'ready' and asset.get('type') in ('video', 'image'):
                assets.append(asset)
    return assets


def director_reply(messages):
    msgs = _agent_messages(messages)
    user_text = _first_user_text(msgs)
    tools = _tool_results(msgs)
    has_assets = any('"assets"' in t for t in tools)
    wants_shot_list = ('镜头表' in user_text) or ('精确' in user_text)
    wants_delete = ('删' in user_text) or ('去掉' in user_text)
    if wants_delete:
        if not any('itm_' in t for t in tools):
            return json.dumps({'action': 'tool', 'tool': 'read_timeline_summary', 'arguments': {}}, ensure_ascii=False)
        summary = next((t for t in tools if 'itm_' in t), '')
        clip_match = re.search(r'\{"id":"(itm_[a-f0-9]{12})"[^{}]*"kind":"clip"', summary)
        if not clip_match:
            clip_match = re.search(r'"id":\s*"(itm_[a-f0-9]{12})"', summary)
        if not clip_match:
            return json.dumps({'action': 'ask', 'question': {'text': '时间线上还没有可删除的片段，要我先按分析结果剪一版吗？', 'options': ['好，先剪一版']}}, ensure_ascii=False)
        return json.dumps({'action': 'emit', 'tool': 'emit_instruction', 'arguments': {
            'goal': '删除第一个片段',
            'human_summary': '删除时间线上的第一个片段',
            'operations': [{'operation': 'delete_item', 'target': {'item_ids': [clip_match.group(1)]}, 'params': {'mode': 'ripple'}, 'expected_outcome': '该片段从时间线移除，后续片段前移补齐'}]
        }}, ensure_ascii=False)
    if wants_shot_list:
        if not has_assets:
            return json.dumps({'action': 'tool', 'tool': 'list_assets', 'arguments': {}}, ensure_ascii=False)
        asset_id, duration = _find_asset(next((t for t in tools if 'ast_' in t), ''))
        if not asset_id:
            return json.dumps({'action': 'ask', 'question': {'text': '项目里还没有可用素材，要先导入并分析素材。', 'options': ['知道了']}}, ensure_ascii=False)
        seconds = 10
        match = re.search(r'(\d+)\s*秒', user_text)
        if match:
            seconds = max(1, min(int(match.group(1)), 600))
        out_ms = seconds * 1000
        if duration > 0:
            out_ms = min(out_ms, duration)
        out_ms = max(1000, out_ms)
        constraints = {'subtitles': {'enabled': True}} if '字幕' in user_text else {}
        return json.dumps({'action': 'emit', 'tool': 'emit_shots_list', 'arguments': {
            'name': '精确镜头表',
            'human_summary': '镜头表：1 段，时长 %.1f 秒' % (out_ms / 1000.0),
            'mode': 'replace',
            'target_duration_ms': out_ms,
            'constraints': constraints,
            'items': [{'order': 1, 'key': 's1', 'asset_id': asset_id, 'source_in_ms': 0, 'source_out_ms': out_ms, 'speed': 1.0}]
        }}, ensure_ascii=False)
    if ('?' in user_text or '？' in user_text) and '剪' not in user_text and '字幕' not in user_text:
        return json.dumps({'action': 'done', 'message': '我会按分析结果给出故事板并落到时间线草稿；你可以直接说“按分析结果剪一个 15 秒左右的成片”来开始。'}, ensure_ascii=False)
    if not has_assets:
        return json.dumps({'action': 'tool', 'tool': 'list_assets', 'arguments': {}}, ensure_ascii=False)
    asset_id, duration = _find_asset(next((t for t in tools if 'ast_' in t), ''))
    if not asset_id:
        return json.dumps({'action': 'ask', 'question': {'text': '项目里还没有可用素材，要先导入并分析素材。', 'options': ['知道了']}}, ensure_ascii=False)
    target_ms = 15000
    match = re.search(r'(\d+)\s*秒', user_text)
    if match:
        target_ms = max(4000, min(int(match.group(1)) * 1000, 600000))
    first = max(2000, min(target_ms // 2, 6000 if target_ms <= 15000 else 12000))
    second = max(2000, target_ms - first)
    beats = [
        {'order': 1, 'purpose': '开场引入', 'duration_range_ms': [max(1500, first - 1000), first + 1000], 'duration_target_ms': first, 'narrative_role': 'hook', 'preferred_asset_ids': [asset_id]},
        {'order': 2, 'purpose': '主体展开', 'duration_range_ms': [max(1500, second - 1000), second + 2000], 'duration_target_ms': second, 'narrative_role': 'build', 'preferred_asset_ids': [asset_id]},
    ]
    constraints = {'subtitles': {'enabled': True}} if '字幕' in user_text else {}
    return json.dumps({'action': 'emit', 'tool': 'emit_storyboard', 'arguments': {
        'name': 'AI 粗剪故事板', 'brief': '按素材分析结果剪一个约 %d 秒的成片' % (target_ms // 1000),
        'target_duration_ms': target_ms, 'duration_range_ms': [max(1000, target_ms - 1000), target_ms + 1000],
        'constraints': constraints, 'beats': beats
    }}, ensure_ascii=False)


def editor_reply(messages):
    msgs = _agent_messages(messages)
    context = _initial_context(msgs)
    tools = _tool_results(msgs)
    stage = 'first_cut' if '[STAGE] first_cut' in context else ('instruction' if '[STAGE] instruction' in context else '')
    has_result = len(tools) > 0
    last_error = has_result and ('"ok":false' in tools[-1] or '"ok": false' in tools[-1])
    if stage == 'instruction':
        instruction = _section_json(context, 'INSTRUCTION') or {}
        operations = []
        for op in instruction.get('operations') or []:
            if not isinstance(op, dict):
                continue
            name = op.get('operation') or ''
            params = dict(op.get('params') or {})
            target = op.get('target') or {}
            ids = target.get('item_ids') or []
            if name in ('update_item', 'delete_item') and ids and 'item_id' not in params:
                params['item_id'] = ids[0]
            operations.append({'operation': name, 'params': params})
        if not has_result:
            if not operations:
                return json.dumps({'action': 'report', 'report': {'summary': '指令为空，无需修改', 'warnings': [], 'issues': []}}, ensure_ascii=False)
            return json.dumps({'action': 'tool', 'tool': 'execute_operations', 'arguments': {'operations': operations}}, ensure_ascii=False)
        summary = '局部修改已执行' if not last_error else '局部修改执行失败，请检查指令'
        return json.dumps({'action': 'tool', 'tool': 'report_stage', 'arguments': {'summary': summary, 'warnings': [], 'issues': [] if not last_error else ['execute_operations 失败']}}, ensure_ascii=False)
    storyboard = _section_json(context, 'STORYBOARD') or {}
    assets = _ready_assets(context)
    asset_ids = {a.get('asset_id'): a for a in assets}
    operations = []
    cursor = 0
    for index, beat in enumerate(storyboard.get('beats') or []):
        if not isinstance(beat, dict):
            continue
        preferred = [a for a in (beat.get('preferred_asset_ids') or []) if a in asset_ids]
        asset = asset_ids.get(preferred[0]) if preferred else (assets[0] if assets else None)
        if asset is None:
            continue
        duration_ms = asset.get('duration_ms') or 0
        rng = beat.get('duration_range_ms') or []
        low = int(rng[0]) if len(rng) >= 2 else 3000
        high = int(rng[1]) if len(rng) >= 2 else low + 2000
        target = max(1000, (low + high) // 2)
        if duration_ms > 0:
            target = min(target, duration_ms)
        source_in = 0 if index == 0 else (min(index * 1000, max(0, duration_ms - target)) if duration_ms > 0 else 0)
        if duration_ms > 0:
            target = min(target, max(1000, duration_ms - source_in))
        source_out = source_in + target
        operations.append({'operation': 'add_item', 'params': {
            'kind': 'clip', 'asset_id': asset.get('asset_id'), 'timeline_start_ms': cursor,
            'source_in_ms': source_in, 'source_out_ms': source_out, 'beat_id': beat.get('id'),
            'name': asset.get('name') or ''
        }})
        cursor += target
    if not has_result:
        if not operations:
            return json.dumps({'action': 'report', 'report': {'summary': '没有可用素材，无法粗剪', 'warnings': [], 'issues': ['素材尚未分析或不支持']}}, ensure_ascii=False)
        return json.dumps({'action': 'tool', 'tool': 'execute_operations', 'arguments': {'operations': operations}}, ensure_ascii=False)
    if last_error:
        return json.dumps({'action': 'report', 'report': {'summary': '粗剪写入失败', 'warnings': [], 'issues': ['execute_operations 返回错误']}}, ensure_ascii=False)
    return json.dumps({'action': 'tool', 'tool': 'report_stage', 'arguments': {
        'summary': '按故事板完成粗剪：%d 段视频，总时长 %.1f 秒' % (len(operations), cursor / 1000.0),
        'warnings': [], 'issues': []
    }}, ensure_ascii=False)

def chat_reply(body):
    messages = body.get('messages') or []
    if not messages:
        return 'OK'
    model = str(body.get('model') or '')
    if 'director' in model:
        return director_reply(messages)
    if 'editor' in model:
        return editor_reply(messages)
    content = messages[0].get('content')
    if isinstance(content, list):
        if any(isinstance(part, dict) and part.get('type') == 'input_audio' for part in content):
            data = ''
            for part in content:
                if isinstance(part, dict) and part.get('type') == 'input_audio':
                    data = str((part.get('input_audio') or {}).get('data') or '')
            choices = [
                '大家好，欢迎来到海边看日落。',
                '现在我们一起在厨房做晚饭。',
                '这是一段用于验证分析链路的测试语音。',
            ]
            digest = hashlib.sha256(data.encode('utf-8')).hexdigest()
            return choices[int(digest[:4], 16) % len(choices)]
        texts = []
        for part in content:
            if isinstance(part, dict) and isinstance(part.get('text'), str):
                texts.append(part['text'])
        prompt = '\n'.join(texts)
        if '请分析这张图片素材' in prompt:
            return json.dumps(image_analysis_response(), ensure_ascii=False)
        if '请按顺序客观描述以上' in prompt:
            found = re.findall(r'帧 (f\d+)（(\d+) ms）：', prompt)
            result = [
                {'frame_id': fid, 'description': frame_description(fid, ms, index)}
                for index, (fid, ms) in enumerate(found)
            ]
            return json.dumps(result, ensure_ascii=False)
        if '这是视频第' in prompt:
            return '这是一个包含彩色测试图案的视频画面，画面中有清晰的几何图形与时间信息。'
        if '请完成两件事' in prompt:
            return json.dumps(segment_summary(prompt), ensure_ascii=False)
        return 'OK'
    if isinstance(content, str):
        prompt = content
        if '请完成两件事' in prompt:
            return json.dumps(segment_summary(prompt), ensure_ascii=False)
        if '你是视频剪辑分析助手' in prompt:
            try:
                index = prompt.rfind('输入：')
                payload = json.loads(prompt[index + 3:].strip()) if index >= 0 else {}
            except Exception:
                payload = {}
            return json.dumps(aggregation_response(payload), ensure_ascii=False)
        if '只输出合法 JSON' in prompt or '请只输出合法 JSON' in prompt:
            return '{}'
        return 'OK'
    return 'OK'


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, fmt, *args):
        return

    def _send(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        length = int(self.headers.get('Content-Length', '0'))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode('utf-8'))
        except Exception:
            self._send(400, {'error': {'message': 'bad json'}})
            return
        path = self.path.split('?')[0]
        log({'path': path, 'model': body.get('model'), 'bytes': len(raw)})
        if MOCK_DELAY > 0:
            time.sleep(MOCK_DELAY)
        if isinstance(body, dict) and (
            isinstance(body.get('audio'), dict) or 'tts' in str(body.get('model') or '').lower()
        ):
            self._send(200, tts_response(body))
            return
        if path.endswith('/embeddings') or path.endswith('/text-embedding/text-embedding'):
            native = path.endswith('/text-embedding/text-embedding')
            raw_input = body.get('input') or []
            if isinstance(raw_input, dict):
                texts = raw_input.get('texts') or []
            elif isinstance(raw_input, str):
                texts = [raw_input]
            else:
                texts = raw_input
            vectors = [deterministic_vector(str(text)) for text in texts]
            if native:
                self._send(200, {
                    'output': {'embeddings': [{'text_index': index, 'embedding': vector} for index, vector in enumerate(vectors)]},
                    'usage': {'input_tokens': 1, 'total_tokens': 1},
                    'request_id': 'mock-native',
                })
            else:
                data = [
                    {'object': 'embedding', 'index': index, 'embedding': vector}
                    for index, vector in enumerate(vectors)
                ]
                self._send(200, {'object': 'list', 'data': data, 'model': body.get('model', 'mock'), 'usage': {'prompt_tokens': 1, 'total_tokens': 1}})
            return
        if path.endswith('/chat/completions'):
            self._send(200, {
                'id': 'mock',
                'model': body.get('model', 'mock'),
                'choices': [{'index': 0, 'message': {'role': 'assistant', 'content': chat_reply(body)}, 'finish_reason': 'stop'}],
            })
            return
        self._send(404, {'error': {'message': 'not found'}})


if __name__ == '__main__':
    log({'event': 'start', 'port': PORT})
    server = ThreadingHTTPServer(('127.0.0.1', PORT), Handler)
    print('mock cloud listening on', PORT)
    server.serve_forever()
