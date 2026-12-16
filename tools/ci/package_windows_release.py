"""校验 main 的 Windows 完整安装包，生成供 MFW 使用的 ZIP 与校验文件。"""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import zipfile


def package(version: str) -> None:
    if not re.fullmatch(r"v1\.14\.\d+", version):
        raise ValueError("无效的发布版本号")
    root = Path("install")
    interface = json.loads((root / "interface.json").read_text(encoding="utf-8"))
    config = json.loads((root / "config/config.json").read_text(encoding="utf-8"))
    if (
        interface["version"] != version
        or interface["github"] != "https://github.com/dengyull/Maa_bbb"
        or "mirrorchyan_rid" in interface
        or config["Compatibility"]["multi_resource_adaptation"]
        or config["Bundle"]["bundle_auto_update"]
        or not config["Update"]["auto_update"]
        or not config["Update"]["force_github"]
        or config["Update"]["resource_update_channel"] != 2
    ):
        raise ValueError("更新来源或版本不符合 main 发布要求")
    for name in (
        "mab.exe", "agent/CustomFile.py", "maafw/MaaFramework.dll",
        "runtimes/win-x64/MaaFramework.dll", "resource/base/model/ocr/rec.onnx",
        "tasks/周常/往世乐土.json",
    ):
        if not (root / name).is_file():
            raise FileNotFoundError(name)
    if not any((root / "characters").rglob("*.json")):
        raise ValueError("缺少角色出招表")

    Path("dist").mkdir(exist_ok=True)
    archive = Path(shutil.make_archive(f"dist/Maa_bbb-win-x86_64-{version}", "zip", root))
    with zipfile.ZipFile(archive) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("安装包校验失败")
    with archive.open("rb") as src:
        digest = hashlib.file_digest(src, "sha256").hexdigest()
    archive.with_suffix(".zip.sha256").write_text(
        f"{digest}  {archive.name}\n", encoding="ascii", newline="\n"
    )


if __name__ == "__main__":
    package(sys.argv[1])
