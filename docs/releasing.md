# MatrixStudio 正式发布维护

v1.0.0 定位为 MatrixStudio 初始正式版，当前桌面入口仍为 V3。仅修改本次任务相关内容，保留无关用户改动；V2 兼容源码、用户工程、无关文件与最近一个验证过的回滚包必须保留。产品展示名称统一为 MatrixStudio，历史 Python 导入路径、CLI 别名和文件格式标识为兼容接口。

本次从旧版 v3.0.2 调整产品版本为 1.0.0，只改变发布标识，不变更 V3 工作台、CLI 命令/别名、工程格式或旧项目迁移接口。用户面对的 CHANGELOG、RELEASE_NOTES、README 和指南不再列 v3.x 为公开发行历史，保留首版功能说明与升级注意。旧版 v3.0.2 数值版本高于 v1.0.0，现有更新比较不会自动发现或一键安装 1.0.0，必须要求用户从官方发布页手动下载完整 ZIP、使用外部 SHA256SUMS.txt 校验 SHA-256，备份安装与工程，保存工程、退出旧程序后完整解压并替换整个程序目录（不可仅替换 EXE）。后续数值更高的正常版本仍遵循更新流程。

## 后续发布流程与门禁

以下为执行规范，不代表操作已完成；实际测试、发布与清理结果以维护进度和最终核验记录为准。赞助图片仅使用授权的本地运行时副本，不改动或另行外传原始素材。

1. 检查 git status、origin/main、当前标签、GitHub Latest Release 和本地 dist。
2. 确定目标版本（当前修正版为 v1.0.2，v1.0.0 保持初始正式版定位），同步 src/fontstudio/__init__.py、pyproject.toml、tools/windows-version.txt 中的版本；窗口标题与关于窗口从 __version__ 读取，不另外硬编码。更新 CHANGELOG.md、RELEASE_NOTES.md、README.md 与使用说明。日常关于界面不常驻展示已退役发行号，旧安装迁移警告集中在 docs/legacy-migration.md 并随包附带。
3. 执行相关测试、全部 test_v3*.py、py_compile 和 git diff --check。子进程测试需要设置 PYTHONPATH 为 src。
4. 使用 build-v3-preview.ps1 -Release -OutputSubdirectory <全新目录> 构建。完整包须含 MatrixStudio.exe、_internal、README、LICENSE、THIRD_PARTY_NOTICES.md、licenses、当前 RELEASE_NOTES.md 与 LEGACY_MIGRATION.md。
5. 使用 tools/package_release.py --directory <目录>/MatrixStudio 生成 MatrixStudio-<版本>-win64.zip 和同级 SHA256SUMS.txt。ZIP 内部的逐文件清单与 ZIP 外部的压缩包校验清单用途不同；上传外部清单。
更新器必须对可恢复网络失败有限重试，保留异常类型与阶段并避免输出临时签名 URL；验证真实 GitHub Release 资产和隔离目录 stage_release（下载、清单校验、SHA-256、安全解压），确认任何失败都不修改安装。替换流程只在用户确认并通过工程/草稿保存检查后安排，并保留回滚目录。
6. **发布门禁：**正式冻结 EXE 必须在 Windows 原生 100% 和 150% 显示缩放下分别运行 --smoke-test <报告路径> 并通过，记录 platform=windows 与 device_pixel_ratio=1.0/1.5，核对启动、正式版本标识、导航和静态输出；Qt 环境变量缩放不能替代原生检查。测试后必须恢复原屏幕设置并记录恢复结果。任一烟测未通过、报告缺失或设置未恢复，均不得发布，也不得据此清理旧版本。
7. 门禁全部通过且获准发布后，只暂存相关文件，正常提交并推送 main，创建目标版本的正式标签及 Release，上传完整 ZIP 与 SHA256SUMS.txt 并设为 Latest。不得重写提交历史、移动已有标签或覆盖已发布资产；修复已发布 EXE 应发布补丁版本。旧版本删除仅限下述条件性授权。
8. 从 GitHub 回下载已上传 ZIP 和外部 SHA256SUMS.txt，重新核对 SHA-256 与本地包一致；检查 GitHub Releases `/latest` API 返回目标标签，官方 Latest 入口指向本次发行。记录回下载校验与 Latest 检查结果。
9. **仅在新 v1.0.0 已发布，且第 8 步 GitHub 回下载校验、`/latest` 检查全部成功之后，才允许删除旧 v3.0.0–v3.0.2 Release 与对应远端标签，并清理本地旧 V3 预览包、中间构建和旧正式包。**此前不得删除或清理；任何校验失败均保留旧版本。保留新正式包及最近一个验证过的回滚包，不得误删该回滚包、V2 兼容源码、V2 包、用户工程或无关文件；不扩大到其它 Release、标签或文件。
后续清理：v1.0.1 验证和回下载完成后，以已验证的 v1.0.0 正式包替代旧 V3 回滚包，删除本地 v3.0.0–v3.0.2 标签及最后的旧 V3 包；保留 v1.0.0 标签/Release/回滚包、V2 兼容源码及包、无关文件与用户数据。更新服务只退役上述三个确切版本（包括同数值的前缀/构建元数据写法），清除相关缓存/ETag/定时状态，不用主版本上限封禁未来版本。

V3 自动更新仅查询本仓库的最新稳定 Release。下载完整 ZIP 后校验 SHA-256，安装前走工程与草稿保存检查，退出后由安装目录之外的 PowerShell 助手替换完整目录并启动新版。旧程序目录保留为 rollback 目录；替换或启动失败时恢复旧安装。源码运行只检查更新并提供发布页入口。新版本首次启动展示更新说明；关于窗口可以离线读取随包发布说明。旧版 v3.0.2 到 v1.0.0 不适用自动升级，必须按上述手动流程处理。

最终维护报告应区分已执行、未执行和阻塞项，包含：修改内容、验证结果、原生双缩放烟测报告与设置恢复记录、新包路径、实际 GitHub 提交/标签/Release 地址、ZIP SHA-256、回下载及 Latest 核验结果、保留的回滚包，以及后续获准实际执行的清理范围。未执行发布时不得声称发布完成。
