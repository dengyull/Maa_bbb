"""桌面端移动输入：用 WASD 键代替屏幕摇杆。

安卓端只有屏幕摇杆（post_touch_down/move/up），桌面端没有摇杆，只能按 WASD。
这些键位节点只定义在 resource_win32 系列资源包里，安卓端探测不到 →
MoveInput.walk 返回 False，调用方继续走原来的摇杆逻辑，安卓行为与现在完全一致。

和 DesktopInput 一样按"节点是否存在"判定平台，不看 controller.type，
这样用户自建的资源包只要提供同名节点即可生效。

注意顺序：必须先松开方向键再结束这一小步，否则角色会一直走下去。
"""
import time
from . import DesktopInput

HOLD_NODE = "桌面-按住{key}"
RELEASE_NODE = "桌面-松开{key}"
# 摇杆行程 dx/dy（像素）折算成 WASD 的判定死区，避免微小偏移被当成移动。
DEAD_ZONE = 18
# 桌面端按键是全速，时长按摇杆比例折减，避免一步跨过头导致来回修正。
DURATION_SCALE = 0.20
MIN_DURATION = 0.06
MAX_DURATION = 0.14
ARROWS = ("W", "A", "S", "D")


def _node(context, name):
    try:
        return context.get_node_data(name)
    except Exception:
        return None


def available(context):
    """桌面端必须同时提供按下和松开节点。"""
    return all(_node(context, node.format(key=key))
               for key in ARROWS for node in (HOLD_NODE, RELEASE_NODE))


def keys_for(dx, dy):
    """只按一个键：前进/后退走 W/S，纯横移才走 A/D。

    摇杆的 dx 只是"边走边微调"，换成键盘后会变成整速斜走（W+D 就是 45°），
    实测偏移过大且需要反复重寻路，所以这里放弃斜向，方向差异交给转视角修正。
    """
    if dy < -DEAD_ZONE:
        return ["W"]
    if dy > DEAD_ZONE:
        return ["S"]
    if dx > DEAD_ZONE:
        return ["D"]
    if dx < -DEAD_ZONE:
        return ["A"]
    return []


def _key_codes(node):
    """兼容 key 单值、数组以及简写节点。直接松键时不能写死默认键码。"""
    if not isinstance(node, dict):
        return []
    action = node.get("action")
    params = action.get("param", {}) if isinstance(action, dict) else node
    value = params.get("key")
    if isinstance(value, int):
        return [value]
    return value if isinstance(value, list) else []


def _release(context, key, codes):
    try:
        result = context.run_action(RELEASE_NODE.format(key=key))
        if result and getattr(result, "success", True):
            return True
    except Exception as exc:
        print(f"MoveInput: 松开 {key} 失败：{exc}", flush=True)
    # 框架停止时可能拒绝执行 KeyUp 节点，按本步按下时读取的原键码兜底。
    released = bool(codes)
    for code in reversed(codes):
        try:
            if not context.tasker.controller.post_key_up(code).wait().succeeded:
                released = False
        except Exception:
            released = False
    return released


def release_all(context):
    """兜底：异常/停止时把四个方向键都松开，避免角色一直走。"""
    released = True
    for key in ARROWS:
        codes = _key_codes(_node(context, HOLD_NODE.format(key=key)))
        if not _release(context, key, codes):
            released = False
    return released


def walk(context, dx=0, duration=.6, dy=-76, stop_event=None):
    """只有未注册桌面节点时返回 False，桌面输入故障不得回退触屏。"""
    keys = keys_for(int(dx), int(dy))
    # 只检查这一步实际用到的方向。两边都缺失时再区分安卓与残缺的桌面配置。
    key = keys[0] if keys else "W"
    down = _node(context, HOLD_NODE.format(key=key))
    up = _node(context, RELEASE_NODE.format(key=key))
    if not down and not up and not DesktopInput.available(context) and not any(
            _node(context, node.format(key=other))
            for other in ARROWS if other != key for node in (HOLD_NODE, RELEASE_NODE)):
        return False
    if not keys:
        return True
    if not down or not up:
        raise RuntimeError(f"缺少桌面移动节点：{(HOLD_NODE if not down else RELEASE_NODE).format(key=key)}")
    codes = _key_codes(down)
    up_codes = _key_codes(up)
    if codes and up_codes and codes != up_codes:
        raise RuntimeError(f"桌面移动 {key} 的按下和松开键码不一致")

    def stopped():
        return ((stop_event is not None and stop_event.is_set())
                or getattr(getattr(context, "tasker", None), "stopping", False))

    if stopped():
        return True
    step = min(MAX_DURATION, max(MIN_DURATION, float(duration) * DURATION_SCALE))
    try:
        result = context.run_action(HOLD_NODE.format(key=key))
        if not result or not getattr(result, "success", True):
            raise RuntimeError(f"桌面移动按下 {key} 失败")
        end = time.monotonic() + step
        while time.monotonic() < end and not stopped():
            time.sleep(.02)
        return True
    finally:
        # 按下回执失败时设备可能已收到了输入。每步只释放本键，不额外松开其余三个键。
        if not _release(context, key, codes):
            raise RuntimeError(f"桌面移动未能松开 {key}")
