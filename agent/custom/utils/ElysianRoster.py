"""战前出战位。通过卡片底部的等级白条定位，选中后以预览中的完整装甲名为准。"""
import numpy as np

from .CharacterProfiles import CHARACTER_PROFILES
from .ElysianPolicy import compare_key
from .ElysianPortraits import PORTRAITS


COLUMNS = (77, 203, 329, 455)
PREVIEW = [772, 570, 302, 54]
# 仅用于核对现有装甲名，不能以简繁差异为由跳过预览或头像检查。
_ARMOR_CHARS = str.maketrans(
    "諜時鎮曉愛願龍臨遊熾馳徹詭戲遺難瞞樂棄機錨塵繪約蹟終協織夢熱騎黃檻獸繚亂銀無斷魘淵識滅輝榮雙櫻彈蒼紅蝕擁輪聖儀裝樣處強襲",
    "谍时镇晓爱愿龙临游炽驰彻诡戏遗难瞒乐弃机锚尘绘约迹终协织梦热骑黄槛兽缭乱银无断魇渊识灭辉荣双樱弹苍红蚀拥轮圣仪装样处强袭",
)


def visible_cards(frame):
    """完整等级条的下缘与头像中心相距 71 像素。按每一列实测位置找可用卡片。"""
    white = frame[:, :520].min(axis=2) > 213
    cards = []
    for x in COLUMNS:
        count = white[:, x-47:x+49].sum(axis=1)
        ends = np.where((count[:-1] > 57) & (count[1:] < 24))[0]
        for y in ends:
            if not 191 <= y <= 614 or count[y-20:y-2].mean() < 28:
                continue
            if white[y-21:y-2, x-13:x-3].mean() < .77:
                continue
            if cards and cards[-1][0] == x and y-71-cards[-1][1] < 75:
                continue
            cards.append((x, int(y)-71))
    return sorted(cards, key=lambda p: (p[1]//14, p[0]))


def preview_text(rows):
    return ''.join(r["text"] for r in sorted(rows, key=lambda v: v["box"][0])
                   if 610 <= r["box"][0] < 1100 and 572 <= r["box"][1]+r["box"][3]/2 <= 622)


def fingerprint(frame, x, y):
    """用头像中心 10×10 个色块的相对明暗作检索，排除边框、爱心和选中标记。"""
    colors = frame[y-30:y+30, x-30:x+30].reshape(10, 6, 10, 6, 3).mean(axis=(1, 3))
    blocks = colors.reshape(100, 3)
    return int.from_bytes(np.packbits(blocks > np.roll(blocks, 37, axis=0)).tobytes(), "big")


def portrait_name(frame, x, y):
    # 等级条的边缘会在相邻像素间波动。只采用距离小且与次选差距足够的结果。
    codes = [fingerprint(frame, x, y + dy) for dy in (-1, 0, 1)]
    ranked = sorted((min((code ^ ref).bit_count() for code in codes), name)
                    for name, ref in PORTRAITS.items())
    distance, name = ranked[0]
    return name if distance <= 28 and ranked[1][0] - distance >= 14 else None


# 仅在头像与选中标记都已吻合时允许这些实测错字，不接受“女武神”等共用前缀。
PREVIEW_ERRORS = {
    "一客逍游": {"客逍游", "三客逍游"},
    "窈窕谍影": {"窈窕课影"},
    "女武神·热砂": {"安武神热砂"},
    "天光驰彻": {"关光驰彻", "光驰彻"},
    "孑遗千星": {"子遗千星"},
    "享乐狂宴·邀影": {"享乐狂宴邀景"},
    "魇夜星渊": {"魔夜星渊"},
    "苍骑士·月魂": {"苍骑王月魂"},
    "影骑士·月轮": {"影骑王月轮"},
}


def selected(frame, x, y):
    # 头像右上角白色“1”号标记，排除仅高亮过渡但未实际选中的情况。
    # 翻页时首排的标记可能被上方固定栏裁掉一部分，仅读取露出的区域。
    badge = frame[max(y-60, 74):y-39, x+35:x+59]
    if badge.size and badge.min(axis=2).mean() > 195:
        return True
    # 首排的 1 号标记可能透过顶部通知条显示为灰色。只在两者重叠时核对
    # 卡片左右两条连续亮边，避免误判为漏点而把已选的队长再次取消。
    if y - 60 >= 116 or y - 39 <= 84:
        return False
    for left in (x - 56, x + 53):
        edge = frame[y-18:y+32, left:left+4]
        if edge.min(axis=2).mean(axis=0).max() < 185:
            return False
    return True


def preview_matches(text, role, portrait):
    if role not in CHARACTER_PROFILES or (portrait and portrait != role):
        return False
    key = compare_key(text.translate(_ARMOR_CHARS)).replace("x", "").lstrip("1")
    names = [name for name in CHARACTER_PROFILES if compare_key(name) in key]
    if names:
        longest = max(len(compare_key(n)) for n in names)
        if [n for n in names if len(compare_key(n)) == longest] != [role]:
            return False
        # 缺了首字的“真理之律者”不能仅凭文字被当成“理之律者”。
        return portrait == role or not any(
            role != n and compare_key(role) in compare_key(n) for n in CHARACTER_PROFILES)
    return portrait == role and key in PREVIEW_ERRORS.get(role, ())


def require_picker(ui, *, filled=False):
    buttons = ''.join(item["text"] for item in ui.read([835, 625, 445, 91]))
    if "确定队伍" in buttons or "確定隊伍" in buttons:
        if "角色详情" in buttons or "角色詳情" in buttons:
            return
        # 点击当前角色会清空队长位，此时没有“角色详情”。可以重新选人，不能提交。
        if not filled and visible_cards(ui.frame):
            preview = preview_text(ui.read(PREVIEW))
            if "队长" in preview or "隊長" in preview:
                return
    raise RuntimeError("无法确认出战位选人页面")


def verify_card(ui, role, x, y):
    """跨帧核对选中标记、头像和预览名称。识别不全时换用更宽的文字区域。"""
    hits = 0
    readings = []
    for roi in (PREVIEW, PREVIEW, [610, 556, 556, 78], [772, 512, 396, 128],
                [825, 575, 167, 44], PREVIEW):
        text = preview_text(ui.read(roi))
        readings.append(text)
        if not selected(ui.frame, x, y):
            return False
        portrait = portrait_name(ui.frame, x, y)
        if preview_matches(text, role, portrait):
            hits += 1
            if hits == 2:
                ui.log(f"已核对出战位 {role}，预览 {text}，位置 ({x}, {y})")
                return True
    ui.log(f"未能确认 {role}，选人预览 {readings}")
    return False


def select_in_picker(ui, role, *, just_opened=False):
    """从当前页向下查找，到底后反向查到列表顶部。无需改变已有排序。"""
    if role not in CHARACTER_PROFILES:
        raise RuntimeError("没有适配该出战角色")
    checked = set()
    for start, end in ((548, 226), (209, 531)):
        previous = None
        for _ in range(12):
            try:
                require_picker(ui)
            except RuntimeError:
                # 桌面端第一下可能没有打开出战位。仅在仍能识别队伍页时重试一次。
                if not just_opened:
                    raise
                require_team(ui)
                ui.tap(112, 320, 1.4)
                require_picker(ui)
            just_opened = False
            frame = ui.frame
            cards = [(x, y, portrait_name(frame, x, y)) for x, y in visible_cards(frame)]
            if not cards:
                raise RuntimeError("未能定位可选装甲，请检查列表或筛选条件")
            grid = frame[85:610, 16:510].astype(np.int16)
            if previous is not None and np.abs(grid - previous).mean() < 2:
                break
            previous = grid
            # 未收录的头像（例如不同服装）只能通过选中后的完整预览名复核。
            choices = [card for card in cards if card[2] == role]
            choices.extend(card for card in cards if card[2] is None)
            for x, y, name in choices:
                if not name:
                    code = fingerprint(frame, x, y)
                    if code in checked:
                        continue
                    checked.add(code)
                tapped = not selected(ui.capture(), x, y)
                if tapped:
                    ui.tap(x, y, .52)
                if verify_card(ui, role, x, y):
                    return
                # 前台桌面控制器偶尔漏点。只补点尚未选中、位置未变的同一张卡。
                # 点已选中的卡会把它取消，预览漏字时也不能再点。
                if tapped and name == role:
                    for dx, dy in ((0, 0), (-14, 9), (10, -8)):
                        if selected(ui.frame, x, y):
                            break
                        require_picker(ui)
                        if portrait_name(ui.frame, x, y) != role:
                            break
                        if not selected(ui.frame, x, y):
                            ui.tap(x + dx, y + dy, .65)
                        if verify_card(ui, role, x, y):
                            return
                if name == role:
                    raise RuntimeError(f"{role} 的头像与预览未能同时确认")
                require_picker(ui)
            ui.swipe(268, start, end)
    raise RuntimeError(f"未找到可确认的 {role}，请检查角色筛选和可用状态")


def require_team(ui):
    result = ui.context.run_recognition("往世乐土-已进入三位导航界面", ui.capture())
    if not result or not result.hit:
        raise RuntimeError("未能确认战前队伍页")


def choose_armor(ui, role):
    require_team(ui)
    ui.tap(112, 320, 1.4)
    select_in_picker(ui, role, just_opened=True)
    # 确定队伍与下一页的开始战斗位置重叠，只有在选人页才允许单击一次。
    require_picker(ui, filled=True)
    ui.tap(1164, 667, 1.5)
    require_team(ui)
