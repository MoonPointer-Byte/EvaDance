# MacBook XMP 创意视频真实中央索引只读验收

本机开发测试，不是面向同事的发布版本。不要在 Mac mini 执行这些启动命令。

## 访问

在 **MacBook Pro** 浏览器打开：

- http://127.0.0.1:5178/

使用原 EVA 二级用户账号登录，进入「工具 → XMP 创意视频」。

此地址读取**真实共享 MySQL 中央素材索引**，但后端位于本机独立测试端口 8001。不是 5177 的模拟预览。原有 EVA 5173/8000 服务保留运行。

## 安全限制

- 允许：登录、素材查询、日期/文件夹/设计师/标签/Local ID 筛选、CSV 导出和只读配置展示。
- 暂时阻止：手动同步、共享配置保存、真实质检提交及其他数据写入，返回 403。
- 仅正式账号登录写入标准会话记录；**未运行数据迁移/历史补抓/真实 XMP API/付费模型**。
- 未启用共享质检历史（EVA_SHARED_XMP_REVIEW_REGISTRY=0）；插件原有本机缓存逻辑仍可用，但不能声称已经实现跨电脑去重。
- 尚未确认中央手动补同步部署兼容性，不建议在真实公司素材上测试。
- 模块管理权限模型：管理员仅做账号与模块审批；获批二级用户可见全部工具功能，开发环境禁写是**生产数据保护机制**，不是管理员与普通用户的权限拆分。

## 当前进程启动方式

后台只读服务：

```sh
cd "/Users/apple/Desktop/电脑文件备份/workspace_副本2/EVA Dance"
EVA_SHARED_XMP_REVIEW_REGISTRY=0 EVA_XMP_DEV_READ_ONLY=1 \
  .venv/bin/python -m uvicorn backend.local_xmp_preview:app --host 127.0.0.1 --port 8001
```

真实前端：

```sh
cd "/Users/apple/Desktop/电脑文件备份/workspace_副本2/EVA Dance/frontend"
npm run dev -- --config vite.xmp-live.config.ts --host 127.0.0.1 --port 5178 --strictPort
```

后端跳过全部 EVA 启动初始化任务，并保护所有除登录外的 API 写请求，防止对共享业务库造成影响。

## 回归结果

- XMP 新功能 8 项隔离测试通过。
- TypeScript + Vite 正式构建通过。
- Python 语法检查、插件 JS 语法检查通过。
- 使用进程内测试账号（仅测试，不创建真实账户）访问共享 MySQL 查询接口：stats、folders、items、CSV 均返回 HTTP 200。
- 未授权直接查询返回 HTTP 401，写接口返回 HTTP 403。
- 旧工作树既有测试故障：插件 74 项中 25 项失败；XMP Python 32 项中 1 项失败。它们在新功能合并前已经存在，合并后插件失败项数量没有增加；**未把旧失败测试认定为修复完成**。

## 回滚与备份

- 本机备份：`~/Downloads/EVA-before-local-XMP-merge-20261022-175250`
- 备份中包含改动前的小体积项目源码（排除 data、dist、node_modules、.venv、.env 和超大产物）、Git 工作区原始补丁、原文件/新文件 SHA-256 清单。
- **data 目录、环境配置及当前素材审核报告没有被覆盖**。
- 备份不包含约 30GB 的历史 data 数据，也不是跨磁盘完整灾备，请不要当作完整生产数据库备份。
- Mac mini 没有任何代码、前端或数据库改动。

## 后续

MacBook 真正运行付费审核、跨同事的共享审核去重或手动补同步之前，仍需 isolated MySQL 实测、旧测试故障修复、权限/会话校验以及必要中央服务适配；不能现在制作面向同事的正式安装包。
