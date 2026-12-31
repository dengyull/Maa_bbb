"""只在本次配置、设备及周期内续办已核实的乐土进度。"""
import hashlib
import json
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from .ElysianRun import _write_snapshot
from ..utils.ElysianDifficulty import DIFFICULTIES
from ..utils.ElysianFocus import win32_hwnd

ROOT = Path(__file__).resolve().parents[3] / "development-notes"
WEEKLY_PENDING = "elysian-weekly-pending.json"
STAGE = "乐土关内-接管"
ENTRY = "往世乐土-入口分流"
HOME = "成功进入游戏主菜单"
SIGNIN = "舰桥-跨日签到页"
CLAIM = "往世乐土-打完领奖-按住alt"
REWARD_PANEL = "往世乐土-打完领奖-已进入领奖入口"
LOBBY = "乐土币-回到大厅"
COINS = "乐土币-检查掉落"
LIMIT_CHECK = "乐土币-恢复获取上限"
BRIDGE = "乐土币-从舰桥返回"
PENDING = "往世乐土-有未完成的进度-直接结算"
RESUME = "往世乐土-继续未完成的挑战"
GUARD = "乐土关内-保留未确认弹窗"
OLD = "乐土币-保留旧局"
CAP = "[JumpBack]往世乐土-打完领奖-乐土币刷满了"
EFFECTS = "[JumpBack]乐土刷级-通用-关卡效果变化"
START = "[JumpBack]启动并进入游戏"
FAIL = "乐土关内-失败停止"


def _game_day(stamp):
    # 国服按北京时间 04:00 换日，不受桌面系统时区和夏令时影响。
    return (datetime.fromtimestamp(stamp, timezone.utc) + timedelta(hours=4)).date()


def _week(stamp):
    return _game_day(stamp).isocalendar()[:2]


def weekly_plan(weekday, profile=None):
    """返回本次可执行的国服周及提示。只有同周同配置的未完成周常可以在设定日后补跑。"""
    if type(weekday) is not int or not 1 <= weekday <= 7:
        raise ValueError("乐土周常日期无效")
    today = _game_day(time.time())
    skip = f"乐土周常安排在周{'一二三四五六日'[weekday - 1]}，今日跳过"
    if today.isoweekday() < weekday:
        return None, skip
    week = list(today.isocalendar()[:2])
    pending = {"week": week, "weekday": weekday, "profile": profile}
    retry = today.isoweekday() > weekday
    if retry:
        try:
            saved = json.loads((ROOT / WEEKLY_PENDING).read_text(encoding="utf8"))
        except FileNotFoundError:
            return None, skip
        if not profile or saved != pending:
            return None, skip
    try:
        done = json.loads((ROOT / "elysian-weekly.json").read_text(encoding="utf8"))
    except FileNotFoundError:
        done = {}
    if done.get("week") == week:
        return None, "乐土周常本周已完成，跳过重复运行"
    if retry:
        return week, "本周乐土上次未完成，按原配置自动补跑"
    if profile:
        # 在第一次前台操作前持久化。失败、手动停止或进程中断时保留。
        # 只用于调度，不能替代下方关内进度的控制器、时效和结算核验。
        ROOT.mkdir(exist_ok=True, parents=True)
        _write_snapshot(ROOT / WEEKLY_PENDING, pending)
    return week, ""


def _binding(context, config, goal, difficulty, reduced, *, device=None):
    if device is None:
        try:
            device = context.tasker.controller.uuid
        except (AttributeError, RuntimeError):
            device = None
    if not isinstance(device, str) or not device:
        # 无法区分控制器时仅允许同一任务使用此记录。
        device = uuid4().hex
    data = [device, config['role'], config['variant'], goal, difficulty, reduced]
    key = hashlib.sha256(json.dumps(data, ensure_ascii=False).encode()).hexdigest()[:24]
    return {'key': key, 'goal': goal, 'id': uuid4().hex}


def _file(binding):
    if not re.fullmatch('[0-9a-f]{24}', binding['key']):
        raise ValueError("无效的任务标识")
    return ROOT / ('elysian-goal-' + binding['key'] + '.json')


def _read(binding, *, resume=False):
    try:
        state = json.loads(_file(binding).read_text(encoding="utf8"))
    except FileNotFoundError:
        return {}
    if not isinstance(state, dict) or state.get('key') != binding['key'] or state.get('goal') != binding['goal']:
        raise ValueError("乐土任务进度不匹配")
    if not resume and state.get('id') != binding['id']:
        if state.get('phase') == 'complete':
            return {}
        raise ValueError("另一次任务已更新进度，保留现场")
    now = time.time()
    if resume:
        age = now - state['updated']
        if state['phase'] == 'complete' or age < 0 or _week(now) != _week(state['updated']):
            return {}
        if age >= 1800 or state.get('session') != binding.get('session'):
            # 周常已结算的成绩可保留至换周，但不能由此认定当前关卡或选人页属于旧局。
            if (binding.get('scheduled_week') != list(_week(now))
                    or state.get('scheduled_week') != binding['scheduled_week']
                    or state['goal'] != 'both' or type(state.get('score')) is not int
                    or state['score'] <= 0
                    or (state['phase'] != 'rewards' and state.get('claimed') is not True)):
                return {}
            state['verify_score'] = state['score']
    if state['phase'] not in ('rewards', 'claimed', 'armed', 'farm', 'farm_failed', 'recheck', 'full', 'complete'):
        raise ValueError("乐土进度阶段无效")
    if state['phase'] in ('armed', 'farm', 'farm_failed', 'recheck'):
        cur, limit = state['drops']
        if not (type(cur) is type(limit) is int and 0 <= cur < limit and state.get('original') in DIFFICULTIES):
            raise ValueError("未找到有效的补刷基线")
    return state


def _save(binding, state, phase, **data):
    state = dict(state, **binding, **data, phase=phase, updated=time.time())
    ROOT.mkdir(exist_ok=True, parents=True)
    _write_snapshot(_file(binding), state)
    print(f"乐土目标 {binding['goal']} · {phase} · 通关积分 {state.get('score')} · "
          f"已补刷 {state.get('rounds', 0)} 局 · 周掉落 {state.get('drops')}", flush=True)


def bind_stage(runner, params):
    binding = params.get('mission')
    if not binding:
        return
    current = _read(binding)
    if current.get('phase') in ('armed', 'farm'):
        _save(binding, current, 'farm')
    elif current or binding['goal'] == 'coins':
        raise ValueError("当前任务阶段不允许另开本局")

    def settled():
        if not runner.settlement_result_seen or not runner.final_clear or not runner.clear_score:
            raise ValueError("尚未确认本局成绩，拒绝交接")
        if current:
            if _read(binding).get('phase') != 'farm':
                raise ValueError("当前补刷已结束，不能重复写入成绩")
            _save(binding, current, 'recheck', last_score=runner.clear_score, rounds=current.get('rounds', 0)+1)
        else:
            _save(binding, current, 'rewards', score=runner.clear_score, rounds=0)

    runner.on_settled = settled


def record_failed_farm(binding):
    """只在本次补刷战败已实际结算、确认返回舰桥后调用。中途退出仍保留 farm。"""
    if not binding or binding['goal'] not in ('both', 'coins'):
        return False
    state = _read(binding)
    if state.get('phase') != 'farm':
        return False
    if binding['goal'] == 'both' and not (state.get('score') and state.get('claimed')):
        raise ValueError("未确认本轮通关及领奖，不能续办补刷")
    # 使本次任务的查币、出击和完成回调失效。只有重新从任务入口恢复才取得新 ID。
    _save(dict(binding, id=uuid4().hex), state, 'farm_failed')
    return True


def capture_drops(binding, drops, original, *, verified_score=None):
    if not binding:
        return
    state = _read(binding)
    if binding['goal'] == 'both' and not (state.get('score') and state.get('claimed')):
        raise ValueError("未确认本轮通关及领奖，不能以币满结束")
    if state.get('phase') in ('farm', 'rewards', 'complete'):
        raise ValueError("关内或领奖流程未核验完成")
    if state.get('verify_score') and state.pop('verify_score') != verified_score:
        raise ValueError("跨窗口补刷前尚未复核本周最高分")
    if state.get('phase') == 'recheck':
        if drops[1] != state['drops'][1] or drops[0] <= state['drops'][0]:
            raise ValueError("补刷掉落没有增加或上限发生变化")
    if state.get('phase') == 'farm_failed':
        # 战败可能没有新增掉落。用户重新启动后以复查值决定完成或再补一局。
        if original != state['original'] or drops[1] != state['drops'][1] or drops[0] < state['drops'][0]:
            raise ValueError("战败结算后周掉落或原难度不符，停止补刷")
    if state.get('phase') in ('armed', 'full') and list(drops) != state['drops']:
        raise ValueError("重启后周掉落变化，无法确认原进度")
    full = drops[0] == drops[1]
    if not full and original not in DIFFICULTIES:
        raise ValueError("无法核实补刷前的原难度")
    _save(binding, state, 'full' if full else 'armed', drops=list(drops), original=original)


def milestone(params):
    binding = params['mission']
    state = _read(binding)
    if params['mark'] == 'claimed':
        if state.get('phase') not in ('rewards', 'claimed') or not state.get('score'):
            raise ValueError("没有已核验的本轮成绩")
        _save(binding, state, 'claimed', claimed=True)
    elif params['mark'] == 'complete':
        if binding['goal'] != 'coins' and not (state.get('score') and state.get('claimed')):
            raise ValueError("本轮尚未通关并确认领奖")
        if binding['goal'] != 'clear' and (state.get('phase') != 'full' or state['drops'][0] != state['drops'][1]):
            raise ValueError("未确认周掉落已满")
        # 先写周常标记。落盘失败时保留可复核的 claimed/full 阶段，避免重开高难局。
        completed = time.time()
        if binding.get("scheduled_week") == list(_week(completed)):
            _write_snapshot(ROOT / "elysian-weekly.json", {
                "week": binding["scheduled_week"], "completed": completed, "goal": binding["goal"],
                "score": state.get("score"), "drops": state.get("drops"),
            })
            try:
                (ROOT / WEEKLY_PENDING).unlink(missing_ok=True)
            except OSError as exc:
                # 完成标记已写入，即使旧的待办仍在也不能再次出击。
                print(f"乐土周常已完成，清理补跑记录失败：{exc}", flush=True)
        _save(binding, state, 'complete')
    else:
        raise ValueError("未知的乐土目标节点")
    return True


def _marker(binding, mark, routes):
    return {"action": {"type": "Custom", "param": {"custom_action": "ElysianConfigure",
             "custom_action_param": {"mission": binding, "mark": mark}}},
            "next": routes, "pre_delay": 0, "post_delay": 0,
            "timeout": 30000, "on_error": [FAIL]}


def _name(item):
    return item['name'] if isinstance(item, dict) else item.removeprefix('[JumpBack]')


def _replace(items, names):
    return [names.get(_name(x), x) for x in items]


def prepare_resume(context, patch, config, goal, difficulty, reduced, ends, scheduled_week=None):
    """在注册通用兜底前收窄恢复入口，不能借新开周常来弥补丢失的领奖步骤。"""
    binding = _binding(context, config, goal, difficulty, reduced)
    if scheduled_week:
        binding['scheduled_week'] = scheduled_week
    if goal == 'both' and win32_hwnd(context):
        # Windows 的控制器 UUID 随窗口改变。只对同一安装目录的桌面周常使用固定索引。
        # 手动任务只接续原窗口半小时内未完成的同配置周常。
        weekly = _binding(context, config, goal, difficulty, reduced, device='weekly:win32')
        weekly['session'] = binding['key']
        if scheduled_week:
            weekly['scheduled_week'] = scheduled_week
        if scheduled_week or _read(weekly, resume=True):
            binding = weekly
    saved = _read(binding, resume=True)
    if saved:
        binding['id'] = saved['id']
        if saved.get('scheduled_week') == list(_week(time.time())):
            binding['scheduled_week'] = saved['scheduled_week']
    else:
        # 覆盖过期任务时，让第一笔记录使用本次 ID。旧记录不能被再次恢复。
        _file(binding).unlink(missing_ok=True)
    config['mission'] = binding
    phase = saved.get('phase')
    if not phase:
        return binding
    print(f"乐土恢复已核验阶段 {phase}", flush=True)
    entry = patch[ENTRY]
    panel = [REWARD_PANEL, *ends[:2]]
    check = {'step': 'coins'}
    if saved.get('verify_score'):
        # 领奖和续局会刷新窗口及时间。先保留核分要求，避免再次中断时丢失。
        _write_snapshot(_file(binding), saved)
        check['verify_score'] = saved['verify_score']
    if goal != 'clear':
        patch[COINS]['action']['param']['custom_action_param'] = check
    if phase == 'rewards' or (phase == 'claimed' and goal == 'clear'):
        # 若已回到舰桥，通过专用入口回乐土，仅检查领奖。不会进入战前出击。
        bridge = context.get_node_data("往世乐土-总任务层")
        patch['乐土目标-回领奖大厅'] = {
            'recognition': bridge['recognition'],
            'next': [CAP, CLAIM, *[n for n in bridge['next'] if _name(n) != "往世乐土-已进入往世乐土"]],
            'timeout': 60000, 'on_error': [FAIL]}
        entry['next'] = [OLD, GUARD, *panel, CLAIM, '乐土目标-回领奖大厅', START]
        return binding
    # 已经领奖，只走查币链。补刷已进入关内时才允许继续本轮，未核验成绩不能另开。
    if saved.get('original'):
        check['original_difficulty'] = saved['original']
    if phase == 'recheck':
        check['previous'] = saved['drops']
    # 只在已核验的查币链上接管残留详情，不能把它当成可选难度的战前页面。
    patch[LIMIT_CHECK] = {'action': patch[COINS]['action'], 'next': ['乐土币-分流'], 'on_error': [FAIL]}
    entry['next'] = [OLD, EFFECTS, GUARD, COINS, LIMIT_CHECK, BRIDGE, LOBBY, START]
    if phase == 'claimed':
        entry['next'][0:0] = panel
    if phase == 'farm' or (phase == 'armed' and not saved.get('verify_score')):
        patch[STAGE]['next'] = [LOBBY]
        patch[PENDING]['next'] = [RESUME]
        entry['next'] = [STAGE, PENDING] + entry['next']
        patch[LOBBY] = {'next': [PENDING] + list(context.get_node_data(LOBBY)['next'])}
        if phase == 'farm':
            patch[COINS]['on_error'] = [FAIL]
    return binding


def add_milestones(context, patch, binding, ends):
    """只在乐土的私有后继中记录成功，公共舰桥和退出任务均不改变。"""
    finish = '乐土目标-已完成'
    patch[finish] = _marker(binding, 'complete', [])
    # 签到只是需要关闭的前景。只有真正命中舰桥才能写入 complete。
    node = context.get_node_data(HOME)
    alias = '乐土目标-' + HOME
    terminal = {HOME: alias}
    patch[alias] = {'recognition': node['recognition'], 'action': node['action'],
                    'next': [finish], 'on_error': [FAIL]}
    for index, name in enumerate(ends):
        routes = patch[name]['next']
        marker = f'乐土目标-已领奖-{index}'
        patch[marker] = _marker(binding, 'claimed', _replace(routes, terminal))
        patch[name]['next'] = [marker]
    done = '乐土币-已满'
    routes = patch.get(done, {}).get('next') or context.get_node_data(done)['next']
    patch.setdefault(done, {})['next'] = _replace(routes, terminal)
