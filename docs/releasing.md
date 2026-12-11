# MatrixStudio 正式发布维护

当前正式桌面入口为 V3。仅修改本次任务相关内容，保留无关用户改动；V2 源码与本地包保持原样。产品展示名称统一为 MatrixStudio，历史 Python 导入路径、CLI 别名和文件格式标识为兼容接口。

1. 检查 git status、origin/main、当前标签、GitHub Latest Release 和本地 dist。
2. 同步修改 src/fontstudio/__init__.py、pyproject.toml、tools/windows-version.txt 中的版本；窗口标题与关于窗口从 __version__ 读取，不另外硬编码。更新 CHANGELOG.md、RELEASE_NOTES.md、README.md 与使用说明。
3. 执行相关测试、全部 test_v3*.py、py_compile 和 git diff --check。子进程测试需要设置 PYTHONPATH 为 src。
4. 使用 build-v3-preview.ps1 -Release -OutputSubdirectory <全新目录> 构建。完整包须含 MatrixStudio.exe、_internal、README、LICENSE、THIRD_PARTY_NOTICES.md、licenses 与当前 RELEASE_NOTES.md。
5. 使用 tools/package_release.py --directory <目录>/MatrixStudio 生成 MatrixStudio-<版本>-win64.zip 和同级 SHA256SUMS.txt。ZIP 内部的逐文件清单与 ZIP 外部的压缩包校验清单用途不同；上传外部清单。
6. 冻结 EXE 在 Windows 原生 100% 和 150% 缩放下运行 --smoke-test <报告路径>，记录 platform=windows 与 device_pixel_ratio=1.0/1.5；Qt 环境变量缩放不能替代原生检查。测试完成后恢复原屏幕设置。
7. 正常提交并推送 main，创建新正式标签及 Release，上传完整 ZIP 与 SHA256SUMS.txt 并设为 Latest。不得重写历史、强制推送或删除已有正式版本。
8. 从 GitHub 下载已上传 ZIP 并重新核对 SHA-256。检查 GitHub Releases latest API 可以返回新标签。
9. 新包通过验证后，本地 V3 只保留最新正式包与最近一个验证过的回滚包，清理更早的 V3 预览和中间构建；保留 V2 包。

V3 自动更新仅查询本仓库的最新稳定 Release。下载完整 ZIP 后校验 SHA-256，安装前走工程与草稿保存检查，退出后由安装目录之外的 PowerShell 助手替换完整目录并启动新版。旧程序目录保留为 rollback 目录；替换或启动失败时恢复旧安装。源码运行只检查更新并提供发布页入口。新版本首次启动展示更新说明；关于窗口可以离线读取随包发布说明。

最终维护报告应包含：修改内容、验证结果、新包路径、GitHub 提交/标签/Release 地址、ZIP SHA-256、保留的回滚包及任何剩余阻塞。
