"""战后蓝色锚点和红紫色门的补充检测。只引导靠近，交互前仍须确认游戏文字。"""
import numpy as np


def shop_row_selected(frame, y):
    """复核商品选中白框，排除相邻行边框和悬停底色。"""
    if frame is None or frame.shape[:2] != (720, 1280) or not 100 <= y < 630:
        return False
    if y < 113:
        # 列表上沿会裁掉首行的上边框。第 9、16 层实测 y=100、108，
        # 左右各有两像素白边且两侧为暗色，底边在 y+92。不能只凭底边认定选中。
        for x in (229, 1241):
            edge = frame[y-10:y+70, x-2:x+4, :3].min(axis=2) > 155
            if (edge[:, 2:4].all(axis=1) & ~edge[:, 0] & ~edge[:, -1]).sum() < 75:
                return False
        band = frame[y+88:y+97, 380:1130, :3]
    else:
        band = frame[y-46:y-30, 380:1130, :3]
    return bool(np.any((band.min(axis=2) > 155).sum(axis=1) > 600))


def shop_sale_glyphs(frame, y, shifts=1):
    """取「已售罄」顶部 7 行红色笔画，逐字归一化。完整样本允许 OCR 框上下偏移。"""
    if getattr(frame, "shape", ()) != (720, 1280, 3):
        return None
    strip = frame[y:y+6+shifts, 380:446].astype(np.float32)
    red = np.maximum(strip[:, :, 2] - strip[:, :, 1] - 25, 0)
    glyphs = np.stack([red[i:i+7].reshape(7, 3, 22) for i in range(shifts)])
    glyphs -= glyphs.mean(axis=(1, 3), keepdims=True)
    # 低对比或缺字的区域不能靠放大噪声得到高相关度。
    return glyphs / np.maximum(np.linalg.norm(glyphs, axis=(1, 3), keepdims=True), 300)


def selected_signet(frame, center):
    """桌面端同时核对目标卡上边框及右下角亮起的确认按钮，避免重复选择取消金框。"""
    if frame is None or frame.shape[:2] != (720, 1280):
        return None

    def gold(crop):
        b, g, r = (crop[:, :, i].astype(np.int16) for i in range(3))
        return (r > 168) & (r - g > 12) & (g - b > 36)

    enabled = gold(frame[655:685, 1022:1048])
    if enabled.mean() < .65:
        return False
    border = gold(frame[max(0, int(center)-41):int(center)-10, 630:1120])
    return bool(border.size and np.any(border.sum(axis=1) > 235))


def _components(mask, radius):
    """先在两个轴上分别膨胀，再合并相邻行重叠的色段，按四连通统计面积。"""
    if not mask.any():
        return
    horizontal = mask.copy()
    for step in range(1, radius + 1):
        horizontal[:, step:] |= mask[:, :-step]
        horizontal[:, :-step] |= mask[:, step:]
    expanded = horizontal.copy()
    for step in range(1, radius + 1):
        expanded[step:] |= horizontal[:-step]
        expanded[:-step] |= horizontal[step:]

    # 每段用 [left, right) 表示，两端补零以保留贴屏边的色段。
    ys, edges = np.nonzero(np.diff(np.pad(expanded, ((0, 0), (1, 1))), axis=1))
    spans = list(zip(ys[::2].tolist(), edges[::2].tolist(), edges[1::2].tolist()))
    parents = list(range(len(spans)))

    def root(i):
        while parents[i] != i:
            parents[i] = parents[parents[i]]
            i = parents[i]
        return i

    # 色段按 (y, x) 排列。上一行已完全落在当前段左侧的部分无需再次检查。
    above = 0
    for i, (y, left, right) in enumerate(spans):
        while above < i:
            row, _, end = spans[above]
            if row >= y or (row == y - 1 and end > left):
                break
            above += 1
        j = above
        while j < i and spans[j][0] == y - 1 and spans[j][1] < right:
            parents[root(i)] = root(j)
            j += 1

    groups = {}
    for i, (y, left, right) in enumerate(spans):
        key = root(i)
        x, top, end, _, area = groups.get(key, (left, y, right, y, 0))
        groups[key] = min(x, left), top, max(end, right), y, area + right - left
    for x, y, right, bottom, area in groups.values():
        yield x, y, right - x, bottom - y + 1, area


def merchant_orb(frame):
    """近处摊位可能超出画幅。用摊前蓝球和右上方暖色棚布辅助估计店主位置。"""
    if frame is None or getattr(frame, "shape", ())[:2] != (720, 1280):
        return None
    b, g, r = (frame[:, :, i].astype(np.int16) for i in range(3))
    blue = (b >= 216) & (b-r > 42) & (b-g > 32) & (g >= 72) & (g-r > 2)
    blue[:120] = blue[470:] = False
    blue[:, :35] = blue[:, 1120:] = False
    candidates = []
    for x, y, w, h, area in _components(blue, 2):
        if not (22 <= w <= 155 and .55*w <= h <= 1.23*w and area > .43*w*h):
            continue
        # 上亮下深的球体，不能用角色蓝发或远处蓝色锚点直接触发交互。
        if g[y:y+h//2, x:x+w].mean() < g[y+h//2:y+h, x:x+w].mean()+14:
            continue
        region = np.s_[max(46, y-2*w):y+5, x+w:min(1279, x+4*w)]
        canopy = (r[region] > 154) & (r[region]-g[region] > 18) & (g[region]-b[region] > 26)
        if canopy.size and canopy.mean() > .08:
            candidates.append((area, min(1220, x+2*w), w))
    return max(candidates)[1:] if candidates else None


def dormant_anchors(frame):
    b, g, r = (frame[:, :, i].astype(np.int16) for i in range(3))
    mask = (b > 175) & (g > 115) & (r < 180) & (b - r > 65) & (g - r > 25)
    mask[:160] = mask[470:] = False
    mask[:, :80] = mask[:, 1100:] = False
    components = []
    for x, y, w, h, area in _components(mask, 2):
        if 25 <= w <= 190 and 5 <= h <= 55 and w / h >= 1.7 and area >= 70:
            components.append({"box": [x, y, w, h], "area": area})
    groups = []
    for item in components:
        _, y, _, h = item["box"]
        group = [i for i in components if abs(i["box"][1] + i["box"][3]/2 - y - h/2) <= 42]
        if 3 <= len(group) <= 4:
            group.sort(key=lambda i: i["box"][0])
            if all(45 <= b["box"][0] - a["box"][0] <= 400 for a, b in zip(group, group[1:])):
                groups.append(group)
    return max(groups, key=lambda g: sum(i["area"] for i in g)) if groups else []


def red_portals(frame):
    b, g, r = (frame[:, :, i].astype(np.int16) for i in range(3))
    masks = [(r > 65) & (b > 40) & (r - g > 45) & (b - g > 25),
             (b > 65) & (b > g * 2) & (b > r * 2)]
    found = []
    for index, mask in enumerate(masks):
        mask[:100] = mask[400:] = False
        mask[:, :100] = mask[:, 1080:] = False
        for x, y, w, h, area in _components(mask, 3):
            if not (15 <= w <= 150 and 60 <= h <= 290 and h / w >= 1.8 and area >= 300):
                continue
            # 门中央有白色刻印图标，紫色地图裂纹没有。
            glyph = frame[y + int(h*.2):y + int(h*.85), x:x+w, :3]
            bright = np.min(glyph, axis=2) > 220
            pixels = np.count_nonzero(bright)
            if pixels < 25:
                continue
            # 逝火的终墓的岩柱缝隙也有高亮像素，但大多带粉色渐变。
            # 红紫门须有以中性白为主的刻印图案。深蓝门保留侧视时的小图标。
            if index == 0 and np.count_nonzero(np.ptp(glyph[bright], axis=1) <= 10) < .7 * pixels:
                continue
            if not any(abs(x + w/2 - a["box"][0] - a["box"][2]/2) < 20 for a in found):
                found.append({"box": [x, y, w, h], "area": area})
    return found
