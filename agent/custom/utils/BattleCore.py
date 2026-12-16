"""
崩坏3战斗逻辑核心
v1.0.0
作者:overflow
"""

from maa.context import Context
from maa.define import OCRResult
import time

import logging
import os
from datetime import datetime, timedelta

class CombatActions:
    """通用战斗功能"""

    def __init__(self, context: Context, role_name: str = ""):
        self.context = context
        self.logger = self._setup_logger(role_name)
        self._clear_old_logs()

    def _setup_logger(self, role_name: str):
        debug_dir = "debug"
        os.makedirs(debug_dir, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d")
        log_file_name = f"custom_{timestamp}.log"
        log_file_path = os.path.join(debug_dir, log_file_name)

        logger = logging.getLogger(__name__)
        logger.setLevel(logging.DEBUG)

        for handler in logger.handlers[:]:
            logger.removeHandler(handler)

        logger.propagate = False

        file_handler = logging.FileHandler(log_file_path, mode="a", encoding="utf-8")
        file_handler.setLevel(logging.DEBUG)

        formatter = logging.Formatter(
            f"%(asctime)s - %(levelname)s - {role_name} - %(message)s"
        )
        file_handler.setFormatter(formatter)

        logger.addHandler(file_handler)

        return logger

    def __del__(self):
        """清理日志记录器资源"""
        try:
            if hasattr(self, "logger") and self.logger:
                # 安全地关闭所有处理器
                for handler in self.logger.handlers[:]:
                    try:
                        handler.close()
                    except:
                        pass
                    self.logger.removeHandler(handler)
        except:
            # 避免在析构函数中抛出异常
            pass

    def _clear_old_logs(self):
        debug_dir = "debug"
        if not os.path.isdir(debug_dir):
            return

        three_days_ago = datetime.now() - timedelta(days=3)
        for root, dirs, files in os.walk(debug_dir):
            for file in files:
                if file.startswith("custom_") and file.endswith(".log"):
                    try:
                        timestamp_str = file.split("_")[1].split(".")[0]
                        file_time = datetime.strptime(timestamp_str, "%Y%m%d")
                        if file_time < three_days_ago:
                            file_path = os.path.join(root, file)
                            os.remove(file_path)
                            self.logger.info(f"已删除过期日志文件: {file_path}")
                    except Exception as e:
                        self.logger.error(f"处理文件 {file} 时出错: {e}")

    def _combat_action(self, node, duration=None):
        """执行前确认战斗画面；长按时长只覆盖本次动作，避免污染后续轮次。"""
        if not self.check_status("战斗逻辑-战斗中") or self.context.tasker.stopping:
            return False
        if duration is None:
            result = self.context.run_action(node)
        else:
            result = self.context.run_action(node, pipeline_override={
                node: {"action": {"param": {"duration": duration}}}
            })
        return bool(result and result.success)

    def wait_ms(self, duration):
        deadline = time.monotonic() + duration / 1000
        while not self.context.tasker.stopping:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return True
            time.sleep(min(remaining, .02))
        return False

    def attack(self):
        return self._combat_action("攻击_action")

    def long_press_attack(self, duration: int = 500):
        return self._combat_action("长按攻击_action", duration)

    def dodge(self):
        return self._combat_action("闪避_action")

    def long_press_dodge(self, duration: int = 1000):
        return self._combat_action("长按闪避_action", duration)

    def use_skill(self, duration: int = 0):
        """武器技，释放后等待 duration 毫秒。"""
        return self._combat_action("武器技_action") and self.wait_ms(duration)

    def use_ultimate_skill(self, duration: int = 0):
        """点按必杀，释放后等待 duration 毫秒。"""
        return self._combat_action("必杀_action") and self.wait_ms(duration)

    def long_ultimate_skill(self, duration: int = 500):
        return self._combat_action("长按必杀_action", duration)

    def down_attack(self, contact: int = 0):
        """
        按下攻击
        按下攻击操作。
        :param contact: 触摸编号
        """
        if self.context.tasker.stopping:
            return False
        self.context.override_pipeline(
            {"按下攻击_action": {"action": {"param": {"contact": contact}}}}
        )
        return self.context.run_action("按下攻击_action")

    def up_attack(self, contact: int = 0):
        """
        松开攻击
        松开攻击操作。
        :param contact: 触摸编号
        """
        self.context.override_pipeline(
            {"松开攻击_action": {"action": {"param": {"contact": contact}}}}
        )
        return self.context.run_action("松开攻击_action")

    def trigger_qte(self, target: int = 1, elysian_realm: bool = False):
        """
        触发QTE/换人
        执行QTE或换人操作。
        :param target: QTE位置(1或2),默认1
        :param elysian_realm: 是否为乐土(英桀支援)QTE。为 True 时会跳过“战斗中”检测，直接点击。
        :return: 点击操作结果
        """
        if target not in (1, 2):
            raise ValueError("target 参数必须为 1 或 2")

        # 模式：
        # - 普通模式：只响应 trigger_qte(x)
        # - 乐土模式：只响应 trigger_qte(x, True)
        elysian_mode_node = self.context.get_node_data("乐土模式")
        in_elysian_mode = bool(elysian_mode_node and elysian_mode_node.get("enabled", False))
        if in_elysian_mode != bool(elysian_realm):
            return False

        if not elysian_realm:
            return self._combat_action(f"qte{target}")
        if self.context.tasker.stopping:
            return False
        result = self.context.run_action(f"qte{target}")
        return bool(result and result.success)

    def lens_lock(self):
        """
        镜头锁定
        执行镜头锁定操作。
        """
        return self._combat_action("锁定视角_action")

    def co_operation(self):#同时可用于触发星之环,还有个T技能乐土,乐土用来触发英桀支援()
        """
        协同者
        协同者操作。
        """
        return self._combat_action("协同者_action")

    def check_status(self, node: str, pipeline_override=None):
        """
        检查状态
        检查指定Pipeline节点状态,返回识别结果。
        :param node: Pipeline节点名
        :param pipeline_override: 节点覆盖参数
        :return: 识别结果或False
        """
        try:
            if self.context.tasker.stopping:
                return False
            image = self.context.tasker.controller.post_screencap().wait().get()
            if image is None:
                return False
            # 识别并返回结果
            result = self.context.run_recognition(node, image, pipeline_override or {})
            if result and result.hit:
                return result
            else:
                return False
        except Exception as e:
            self.logger.exception(node + ":" + str(e))
            return False

    def check_ultimate_energy_bar(self) -> bool:
        """
        检查必杀技能能量条
        检查必杀技能能量是否足够,足够时返回True。
        :return: bool
        """
        try:
            if self.context.tasker.stopping:
                return False
            image = self.context.tasker.controller.post_screencap().wait().get()
            if image is None:
                return False
            # 识别并返回结果
            energy_result = self.context.run_recognition("技能_能量条", image)
            ultimate_energy_result = self.context.run_recognition(
                "技能_必杀能量", image
            )
            if (
                energy_result
                and energy_result.hit
                and isinstance(energy_result.best_result, OCRResult)
                and ultimate_energy_result
                and ultimate_energy_result.hit
                and isinstance(ultimate_energy_result.best_result, OCRResult)
            ):
                result = energy_result.best_result.text
                try:
                    current_energy, max_energy = map(int, result.split("/"))
                    # 返回int百分比血量
                    print(f"当前必杀技能能量: {current_energy}/{max_energy}")
                    ultimate_energy = int(ultimate_energy_result.best_result.text)
                    print(f"需要必杀技能能量: {ultimate_energy}")
                    if current_energy >= ultimate_energy:
                        return True
                    else:
                        return False
                except ValueError:
                    return False
            else:
                return False

        except Exception as e:
            self.logger.exception("检查技能_能量条:" + str(e))
            return False

    def get_hp_percent(self, return_percent: bool = True) -> int:
        """
        获取当前血量百分比
        识别当前角色血量百分比。
        :return: int,血量百分比(0~100)
        """
        image = self.context.tasker.controller.post_screencap().wait().get()
        if image is None:
            return 0
        result = self.context.run_recognition("检查血量百分比", image)

        if result and result.hit and isinstance(result.best_result, OCRResult):
            result = result.best_result.text
            try:
                current_hp, max_hp = map(int, result.split("/"))
                if max_hp <= 0:
                    return 0
                if return_percent:
                    hp_percent = int((current_hp / max_hp) * 100)
                    return min(max(hp_percent, 0), 100)
                else:
                    return max_hp
            except ValueError:
                return 0
        else:
            return 0

    def switch(self):
        """
        切换角色
        切换当前-战斗中的角色。
        """
        switch_node = self.context.get_node_data("切换角色开关")
        if self.context.tasker.stopping or not switch_node or not switch_node.get("enabled"):
            print("切人逻辑开关未开启,跳过")
            return

        # 记录目前角色生命值
        current_hp = self.get_hp_percent(False)
        target_node = self.context.get_node_data("准备切换角色")
        if target_node is None:
            target = 1
        else:
            target = target_node.get("post_delay", 1)
            if target not in [1, 2]:
                print("没有目标可切换")
                return

        if not current_hp or not self.trigger_qte(target):
            return
        print(f"切换目标: {target}")

        # 以真实时间限制重试，避免 OCR 连续漏检时重复点击数百次。
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline and self.wait_ms(100):
            observed = self.get_hp_percent(False)
            if observed and observed != current_hp:
                print("切换成功")
                break
            if self.check_status("本关卡无法复活"):
                if self.context.tasker.stopping:
                    return
                self.context.tasker.controller.post_click(642, 420).wait()
                target += 1
                self.context.override_pipeline({"准备切换角色": {"post_delay": target}})
                if target > 2:
                    print("切换失败,无法切换到角色")
                    return
            if not self.trigger_qte(target):
                break
            for _ in range(5):
                if time.monotonic() >= deadline or not self.attack():
                    break
        if not self.context.tasker.stopping:
            self.context.override_pipeline({"战斗逻辑-识别人物": {"enabled": True}})
