#!/usr/bin/env python3
"""Build relocatable macOS-arm64 offline zip from *committed Git* source only.

Run after offline python/node/wheel/ffmpeg assets are acquired and audited.
Private credentials, databases, user videos and browser history never enter ZIP.
"""
from __future__ import annotations
import argparse,hashlib,json,os,shutil,subprocess,tarfile,zipfile
from datetime import datetime
from pathlib import Path

ROOT=Path(__file__).resolve().parents[2]
ASSETS=ROOT/"dist/rc1-deps"
DOWNLOADS=ASSETS/"downloads"
WHEELS=ASSETS/"wheels"
PLUGIN="extensions/evadance-video-review"
RELEASE="EvaDance_20261028_macOS_AppleSilicon_离线安装_RC2"

def run(*cmd):
    return subprocess.check_output(cmd,cwd=ROOT,text=True).strip()

def sha(path):
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for data in iter(lambda:f.read(1024*1024),b""):h.update(data)
    return h.hexdigest()

def script(label,action):
    return (f'#!/bin/bash\nset -e\nHERE="$(cd "$(dirname "$0")" && pwd)"\n'
            f'exec /bin/bash "$HERE/app/scripts/release/offline-{action}.sh" "$HERE"\n')

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("--assets",type=Path,default=ASSETS)
    ap.add_argument("--output",type=Path,default=ROOT/"dist/releases")
    args=ap.parse_args()
    deps=args.assets/"downloads"; wheels=args.assets/"wheels"
    check={
        "python-arm64.tar.gz":deps/"python-3.12.16-arm64.tar.gz",
        "node-arm64.tar.xz":deps/"node-v22.23.4-darwin-arm64.tar.xz",
        "ffmpeg":deps/"ffmpeg",
        "ffprobe":deps/"ffprobe",
    }
    for name,p in check.items():
        if not p.is_file() or p.stat().st_size<50000:raise RuntimeError(f"缺少离线依赖 {name}: {p}")
    found=list(wheels.glob("*.whl"))
    if len(found)<40:raise RuntimeError(f"离线 Python wheel 不完整（{len(found)} 份）")
    if run("git","status","--porcelain","--untracked-files=no") != "":
        # The build is intentionally from HEAD, not from dirty files.
        print("提醒：有尚未提交的本机修改，不会进入安装包")
    head=run("git","rev-parse","HEAD")
    ver=json.loads((ROOT/PLUGIN/"manifest.json").read_text())["version"]
    if ver!="1.15.1":raise RuntimeError(f"预期插件1.15.1，但发现 {ver}")
    stage=args.output/RELEASE
    if stage.exists():shutil.rmtree(stage)
    app=stage/"app";app.mkdir(parents=True)
    args.output.mkdir(parents=True,exist_ok=True)
    arc=args.output/"source-from-commit.tar"
    with arc.open("wb") as out:
        subprocess.run(["git","archive","--format=tar","HEAD"],cwd=ROOT,stdout=out,check=True)
    with tarfile.open(arc,"r") as tf:
        tf.extractall(app,filter="data")
    arc.unlink()
    if not (app/PLUGIN/"manifest.json").exists():raise RuntimeError("Git 提交未包含插件")
    frontend_modules=ROOT/"frontend/node_modules"
    if not (frontend_modules/"vite").is_dir():raise RuntimeError("缺少已安装的前端依赖")
    installed_modules=app/"frontend/node_modules"
    shutil.copytree(frontend_modules, installed_modules, symlinks=False)
    # npm's .bin entrypoints are relative symlinks. Copying their target bytes
    # produces broken scripts (e.g. tsc -> ../lib/tsc.js instead of
    # ../typescript/bin/tsc). Reconstruct only links internal to node_modules.
    for entry in (frontend_modules/".bin").iterdir():
        if not entry.is_symlink():
            continue
        target=(entry.parent / entry.readlink()).resolve()
        try:
            target.relative_to(frontend_modules.resolve())
        except ValueError:
            raise RuntimeError(f"Unexpected npm binary outside node_modules: {entry}")
        output=installed_modules/".bin"/entry.name
        if output.exists() or output.is_symlink():
            output.unlink()
        output.symlink_to(entry.readlink())
        if not output.exists():
            raise RuntimeError(f"Broken frontend binary link: {output}")
    # Archive formats can dereference npm's relative .bin symlinks. The
    # offline installer always reconstructs them using this trusted link map.
    link_map={
        entry.name: str(entry.readlink())
        for entry in (frontend_modules/".bin").iterdir()
        if entry.is_symlink()
    }
    (app/"scripts/release/npm-bin-links.json").write_text(
        json.dumps(link_map,ensure_ascii=False,indent=2),encoding="utf-8"
    )
    compiled=ROOT/"frontend/dist"
    if compiled.is_dir():shutil.copytree(compiled,app/"frontend/dist",dirs_exist_ok=True)
    d=stage/"deps";d.mkdir()
    for dest,src in check.items():shutil.copy2(src,d/dest)
    shutil.copytree(wheels,d/"wheels")
    plugin=stage/"浏览器插件"/"EvaDance视频审核插件"
    # Do not flatten this directory: manifest.json references nested icons/*
    # and future releases may add other nested extension resources.
    shutil.copytree(app/PLUGIN,plugin,ignore=shutil.ignore_patterns(
        "tests","__pycache__",".DS_Store","*.zip","*.log"))
    manifest=json.loads((plugin/"manifest.json").read_text(encoding="utf-8"))
    required=set(manifest.get("icons",{}).values())
    action=manifest.get("action",{})
    default_icon=action.get("default_icon",{})
    if isinstance(default_icon,str):
        required.add(default_icon)
    elif isinstance(default_icon,dict):
        required.update(default_icon.values())
    for key in ("background","options_page","options_ui","side_panel"):
        val=manifest.get(key)
        if key=="background" and isinstance(val,dict):
            required.update(val.get("scripts",[]))
            if val.get("service_worker"):required.add(val["service_worker"])
        elif key=="options_page" and isinstance(val,str):required.add(val)
        elif key=="options_ui" and isinstance(val,dict):
            if val.get("page"):required.add(val["page"])
        elif key=="side_panel" and isinstance(val,dict):
            if val.get("default_path"):required.add(val["default_path"])
    for content_entry in manifest.get("content_scripts",[]):
        required.update(content_entry.get("js",[]))
        required.update(content_entry.get("css",[]))
    if action.get("default_popup"):required.add(action["default_popup"])
    for rule in manifest.get("web_accessible_resources",[]):
        for name in rule.get("resources",[]):
            if "*" not in name:required.add(name)
    # Every manifest-referenced file must exist before the ZIP is created.
    for name in sorted(required):
        path=(plugin/name).resolve()
        if not path.is_relative_to(plugin.resolve()) or not path.is_file():
            raise RuntimeError(f"PLUGIN_ASSET_MISSING: {name}")
    print("PLUGIN_ASSETS_VERIFIED",len(required),sorted(required))
    (stage/"安装 EVA.command").write_text(script("安装","install"),encoding="utf-8")
    (stage/"启动 EVA.command").write_text(script("启动","start"),encoding="utf-8")
    (stage/"停止 EVA.command").write_text(script("停止","stop"),encoding="utf-8")
    for f in stage.glob("*.command"):f.chmod(0o755)
    docs=(
      "EVA 离线候选安装包 RC2 - Apple Silicon M 系列 Mac（2026-10-28）\n\n"
      "1. 在新电脑解压完整 ZIP（不要只复制 .command）。\n"
      "2. 双击「安装 EVA.command」。运行环境全部随包提供，无需 Homebrew、pip 或 npm 联网下载。\n"
      "3. 根据管理员提供的数据库信息填写主机、用户和密码。若管理员单独发放 client.env，可放在安装包根目录后再安装；密码不会包含在公开 ZIP 中。\n"
      "4. 双击「启动 EVA.command」，浏览器访问 http://127.0.0.1:5173 。停止请双击「停止 EVA.command」。\n"
      "5. Edge 地址栏打开 edge://extensions/，启用开发者模式，点击「加载解压缩的扩展程序」，选择「浏览器插件/EvaDance视频审核插件」。\n"
      "6. 打开扩展的「选项」，将平台地址设为 http://127.0.0.1:5173 并保存。\n"
      "7. 在 EVA → XMP 创意视频 → 中央素材查询 设置本机报告输出文件夹；插件可勾选审核完成自动保存。\n\n"
      "注意：\n"
      "- 仅适用于 macOS arm64，不适用于 Intel Mac。安装脚本不会修改系统 Python/Node。\n"
      "- 安装包不含公司账号、API Key、数据库密码、审查视频和历史报告。\n"
      "- 仍需要与公司数据库的网络连接、合法账号权限及审核模型服务。\n"
      "- 此为 RC 候选包，应先用一台非生产电脑进行安装验收，不要直接替换 Mac mini 生产项目。\n"
      "- 如果端口 8000/5173 被其他 EVA 占用，启动脚本会拒绝启动；不要强制关闭其他 EVA 进程。\n"
      "- 未签名的 .command 如被 macOS 阻止，可在系统设置的隐私与安全性中核查来源后选择打开。\n"
      "- Python 运行时: astral-sh/python-build-standalone (20261026), Node: nodejs.org v22.23.4。\n"
      "- ffprobe: @ffprobe-installer/darwin-arm64 5.0.1，ffmpeg: MacBook 原有静态供应商二进制。\n"
      "- 请遵守随附 Python/Node/FFmpeg 及第三方 Python 包的各自许可证。\n"
    )
    (stage/"使用说明.txt").write_text(docs,encoding="utf-8")
    meta={"release":RELEASE,"commit":head,"plugin_version":ver,
          "platform":"darwin-arm64","python":"3.12.16","node":"22.23.4",
          "wheels":len(found),"built_at":datetime.now().isoformat()}
    (stage/"版本信息.json").write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding="utf-8")
    exclude={".env","client.env",".sqlite",".sqlite3"}
    for f in stage.rglob("*"):
        if f.is_file() and (f.name in exclude or (f.suffix in (".pem",".key"))):
            raise RuntimeError(f"安装包可能含私密文件：{f}")
    checks=[]
    for f in sorted((stage/"deps").rglob("*")):
        if f.is_file():checks.append(sha(f)+"  "+str(f.relative_to(stage)))
    (stage/"SHA256SUMS.txt").write_text("\n".join(checks)+"\n",encoding="utf-8")
    out=args.output/(RELEASE+".zip")
    if out.exists():out.unlink()
    with zipfile.ZipFile(out,"w",compression=zipfile.ZIP_DEFLATED,compresslevel=5,allowZip64=True) as z:
        for f in stage.rglob("*"):
            if f.is_file():z.write(f,arcname=str(Path(RELEASE)/f.relative_to(stage)))
    with zipfile.ZipFile(out) as z:
        if z.testzip() is not None:raise RuntimeError("ZIP 校验失败")
        # Validate the actual distributed bytes, not just the staging tree.
        entries=set(z.namelist())
        prefix=f"{RELEASE}/浏览器插件/EvaDance视频审核插件/"
        missing=[name for name in sorted(required) if prefix+name not in entries]
        if missing:
            raise RuntimeError(f"ZIP 缺少插件资源：{missing}")
        for icon in ("icons/icon16.png","icons/icon32.png","icons/icon48.png","icons/icon128.png"):
            if prefix+icon not in entries:raise RuntimeError(f"ZIP 缺少图标 {icon}")
        print("ZIP_PLUGIN_ICONS_VERIFIED",4)
    print("BUNDLE_PATH",out)
    print("BUNDLE_BYTES",out.stat().st_size)
    print("STAGING_FOLDER",stage)
    print("PACKAGE_SHA256",sha(out))
    print("BUILD_INFO",json.dumps(meta,ensure_ascii=False))
if __name__=="__main__":main()
