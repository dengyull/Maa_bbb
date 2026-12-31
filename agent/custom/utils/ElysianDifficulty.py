"""深层序列难度选择。只在下拉菜单内滑动，最终以底栏核对结果。"""
import re

from .ElysianFocus import retry_foreground_click, win32_hwnd


DIFFICULTIES = {
    "1": "空无", "1.5": "死荫", "1.75": "劫烧", "2": "沦没",
    "2.25": "戒约", "2.5": "侵蚀", "2.75": "终尽",
}
_DIFFICULTY_CHARS = str.maketrans("無蔭燒淪沒約蝕終盡積", "无荫烧沦没约蚀终尽积")


def _multiplier(text):
    # 选中栏右端的上箭头有时被 OCR 拼成 1 或 へ，必须同时匹配档名和倍率。
    label = re.sub(r"[\s:：]", "", text.translate(_DIFFICULTY_CHARS))
    for value, name in DIFFICULTIES.items():
        if re.fullmatch(name + r"积分[xX×]" + re.escape(value) + r"[1∧^↑へヘ]?", label):
            return value
    return None


def _read(ui):
    for roi in ([582, 235, 279, 369], [573, 247, 296, 355], None):
        rows = ui.read(roi, check_effects=True)
        current, visible = set(), {}
        for row in rows:
            x, y, w, h = row["box"]
            if not 588 <= x < 750 or x + w > 860:
                continue
            value = _multiplier(row["text"])
            if value is None:
                continue
            if 539 <= y and y + h <= 598:
                current.add(value)
            # 末行只露出上半截时也能读出完整名称，不能直接点击。
            if 250 <= y and y + h <= 527 and h >= 20:
                visible[value] = y + h // 2
        frame = getattr(ui, "frame", None)
        popup = (getattr(frame, "shape", ())[:2] == (720, 1280)
                 and (frame[260:520, 600:840] > 215).mean() > .65)
        if len(current) == 1 and (len(visible) >= 2 or (not visible and not popup)):
            return current.pop(), visible
    raise RuntimeError("未能核对深层序列底栏难度或下拉菜单，已停止")


def _tap_and_read(ui, current, visible, option=None):
    """桌面端可能只高亮选项，未实际切换。只能在原菜单仍然稳定时补按一次。"""
    point = (694, visible[option]) if option else (720, 567)
    ui.tap(*point)
    after = _read(ui)
    if not win32_hwnd(getattr(ui, "context", None)):
        return after

    def unchanged():
        value, rows = after
        if value != current or rows.keys() != visible.keys():
            return False
        if any(abs(rows[key] - y) > 4 for key, y in visible.items()):
            return False
        frame = getattr(ui, "frame", None)
        if getattr(frame, "shape", None) != (720, 1280, 3):
            return False
        if visible:
            return (frame[260:520, 600:840] > 215).mean() > .65
        # 菜单关闭时只允许重按底栏，不在战斗按钮所在的右侧区域重试。
        return option is None and (frame[260:520, 600:840] > 215).mean() < .35

    if unchanged():
        ui.wait(.25)
        after = _read(ui)
        if unchanged() and retry_foreground_click(ui.context, point):
            ui.log("难度选择未生效，已核对原游戏、底栏和菜单位置并前台补按一次")
            ui.wait(.65)
            after = _read(ui)
    return after


def select_difficulty(ui, difficulty):
    """选择指定倍率，留空时保留原难度。返回菜单关闭后实际识别到的倍率。"""
    if difficulty != "" and difficulty not in DIFFICULTIES:
        raise RuntimeError(f"不支持的深层序列难度倍率 {difficulty}")
    current, visible = _read(ui)
    target = difficulty or current
    if current == target:
        if visible:
            current, visible = _tap_and_read(ui, current, visible)
    else:
        ui.log(f"切换深层序列难度 {DIFFICULTIES[current]} → {DIFFICULTIES[target]}")
        if not visible:
            current, visible = _tap_and_read(ui, current, visible)
        for attempt in range(3):
            if target in visible:
                current, visible = _tap_and_read(ui, current, visible, target)
                break
            if not visible or attempt == 2:
                raise RuntimeError(f"未在难度下拉菜单找到完整的{DIFFICULTIES[target]}选项")
            if float(target) < min(map(float, visible)):
                ui.swipe(694, 275, 499)
            elif float(target) > max(map(float, visible)):
                ui.swipe(694, 499, 275)
            else:
                raise RuntimeError(f"难度菜单漏读{DIFFICULTIES[target]}，停止选择")
            current, visible = _read(ui)
    if visible or current != target:
        raise RuntimeError(f"深层序列难度核对失败，目标 ×{target}，底栏 ×{current}，请检查下拉菜单")
    ui.log(f"已核对深层序列难度 {DIFFICULTIES[current]} ×{current}")
    return current
