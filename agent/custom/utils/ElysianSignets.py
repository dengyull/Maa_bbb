"""乐土刻印观察记录及商店跨页排序。只保留 OCR 商品信息，不复用历史购买坐标。"""
import json
import time

from .ElysianPolicy import (SIGNET_FAMILIES, score_signet, signet_reason, gate_order,
                            signet_key, signet_family)


# 关内选卡与商店实测标题。只用体系作导航，不把见到过的候选当成已获得。
OBSERVED = {
    "真我": ["初念", "初见", "初醒", "初绽", "初程"],
    "黄金": ["溪流的宣叙", "美酒的宣叙", "宝玉的宣叙", "乐园的宣叙", "飞鸟的宣叙", "黄金的咏叹", "黄金的余音"],
    "浮生": ["纵使寻得", "与谁言说", "行路漫漫", "旧梦如昨", "玄衣不再", "日月蹉跎",
             "浮生茫茫，百态皆苦", "浮生历历，百态无常", "怎堪梦醒，难觅归途", "如羽随风，似浪逐流"],
    "救世": ["施予者的金杯", "守望者的坠饰", "猎杀者的假面", "求道者的法衣"],
    "鏖灭": ["命路·命舛·命刻", "无妄·无心·无归", "唯神·唯我·唯一", "剑锋·剑冢·剑痕",
             "鏖斗·鏖战·鏖杀·鏖灭", "鏖兵·鏖剪·鏖馘·鏖灭"],
    "天慧": ["天眼之箴言", "天耳之箴言", "他心之箴言", "神足之箴言", "漏尽之箴言", "宿命之箴言"],
    "戒律": ["其一，不可背叛", "其二，不可欺瞒", "其三，不可暴戾", "其五，不可伪言", "其六，不可沉沦",
             "汝，当为戒律所佑", "汝，当受万般戒律", "汝，当以此身为束"],
    "空梦": ["钢刃逆卷之「尾」", "灵动的「P&C」", "值钱的，闪闪的", "猫猫之箴言", "行商者的哲学",
             "空幻·空灵·空想·空梦", "空梦·空集·空我·空欢"],
    "旭光": ["亵渎不归之「爪」", "逆结七罪之「心」"],
    "无限": ["利齿的「V」", "吻毒的「E」", "栖影的「C」"],
    "繁星": ["黄色的，暖暖的", "白色的，亮亮的", "红色的，热热的", "灰色的，空空的",
             "黑色的，暗暗的", "蓝色的，冷冷的"],
    "螺旋": ["第一幕「魔术」", "第二幕「钟摆」", "第三幕「矛盾」", "第四幕「汤匙」",
             "第五幕「蛛丝」", "第六幕「嗤笑」", "第八幕「伪饰的厅堂」", "幕间剧「逆转的螺旋」"],
    "刹那": ["缭乱百花「梅」", "缭乱百花「菖蒲」", "缭乱百花「藤」"],
}


def load_families(state, path):
    for family, names in OBSERVED.items():
        for name in names:
            state.signet_families[signet_key(name)] = family
    if path.is_file():
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
        except (ValueError, OSError):
            return
        if isinstance(saved, dict):
            for name, family in saved.items():
                if isinstance(family, str) and family in SIGNET_FAMILIES:
                    state.signet_families.setdefault(signet_key(name), family)


def rank_rows(rows, state, family=""):
    ranked = []
    for row in rows:
        title = row.get("title", row["text"])
        detail = row["text"] if "title" in row else row.get("detail", "")
        label = family or signet_family(title, state)
        ranked.append({**row, "text": title, "detail": detail, "family": label,
                       "score": score_signet(title, state, detail, label),
                       "reason": signet_reason(title, state, detail, label)})
    # 同效果的混合奖励、商店商品，再按本角色尚缺的体系和价格排序。
    order = {name: i for i, name in enumerate(gate_order(state))}
    return sorted(ranked, key=lambda r: (-r["score"], order.get(r["family"], len(order)), r.get("price", 0)))


def log_candidates(output, state, source, ranked, family="", chosen="", **extra):
    if not output:
        return
    entry = {"at": time.strftime("%Y-%m-%d %H:%M:%S"), "source": source, "floor": state.floor,
             "family": family, "candidates": ranked, "chosen": chosen, **extra}
    with (output / "signets.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps(entry, ensure_ascii=False) + "\n")
    if source == "选卡" and family in SIGNET_FAMILIES:
        for row in ranked:
            key = signet_key(row["text"])
            if sum(c.isalpha() for c in key) >= 2:
                state.signet_families.setdefault(key, family)


class ShopInventory:
    """向下查到列表稳定后再选；购买时重新找行。漏读时宁可跳过，不能点旧坐标。"""
    MAX_SCROLLS = 6

    def __init__(self):
        self.goods = {}
        self.sale_glyphs = None
        self.retry_order = None
        self.page = self.scrolls = self.repeated = self.searches = 0
        self.signature = None
        self.scanned = False

    def observe(self, rows):
        signature = tuple((signet_key(r["title"]), r["price"]) for r in rows)
        self.repeated = self.repeated + 1 if signature == self.signature else 0
        self.signature = signature
        for row in rows:
            key = signet_key(row["title"])
            if not key:
                continue
            old = self.goods.get(key)
            if not old or len(row["text"]) >= len(old["text"]):
                self.goods[key] = dict(row, page=self.page)
        if self.repeated >= 2 or self.scrolls >= self.MAX_SCROLLS:
            self.scanned = True
        if not self.scanned:
            self.page += 1
            self.scrolls += 1

    def locate(self, desired, rows):
        key = signet_key(desired["title"])
        anchors = []
        for row in rows:
            visible = signet_key(row["title"])
            if visible == key and row["price"] == desired["price"]:
                self.page = desired["page"]
                self.searches = 0
                return row, 0
            old = self.goods.get(visible)
            if old and old["price"] == row["price"]:
                anchors.append((abs(old.get("y", 0) - row.get("y", 0)), old["page"], old.get("y", 0)))
        # 触底空滑也会累计页码。跨屏时以相对初扫位置偏移最小的在售行校准，只用于寻址。
        if anchors:
            self.page = min(anchors)[1]
        if self.searches >= self.MAX_SCROLLS + 2:
            self.searches = 0
            return None, 0
        self.searches += 1
        # 滚动后同一页的首件可能还在画面上方。若可见商品初扫时都排在目标之后，继续往回找。
        above = anchors and min((page, y) for _, page, y in anchors) > (desired["page"], desired.get("y", 0))
        direction = -1 if above or self.page > desired["page"] or self.page == self.MAX_SCROLLS else 1
        self.page = max(0, self.page + direction)
        return None, direction
