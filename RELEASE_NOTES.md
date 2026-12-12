# MatrixStudio v1.0.2｜自动更新连接稳定性修正版

v1.0.0 是 MatrixStudio 初始正式版；v1.0.2 修复自动更新遇到间歇性连接失败时直接中止且不显示原因的问题，不改变工程格式、点阵数据或导出行为。

## 自动更新修复

- 对临时 TLS 握手/连接中断、超时和 HTTP 408/425/429/5xx 做最多三次有限重试，退避 0.5 秒、1.5 秒；校验、路径和永久 HTTP 错误不会重试。
- 下载、SHA-256 校验或安全解压失败时，关于页显示失败阶段、异常类型和原因。错误详情不会输出带临时签名参数的下载 URL。
- 每次失败都会清理不完整暂存；校验和安全解压成功前不触碰当前安装目录。用户仍须确认并通过工程/草稿保存检查后，才安排程序退出与完整目录替换；旧目录保留供回滚。
- 对真实公开 Release 运行器执行下载、校验和隔离暂存回归；具体结果与范围见版本维护记录。

## 下载与升级

从[官方发布页](https://github.com/shi-de/MatrixStudio/releases/latest)下载 **MatrixStudio-1.0.2-win64.zip**，使用同页外部 **SHA256SUMS.txt** 核对 ZIP 的 SHA-256。v1.0.1 可在软件内检查并更新至本版；若临时网络问题仍失败，界面会展示具体错误，可稍后重试或手动下载完整 ZIP。早期旧安装的手动迁移步骤见[旧安装迁移说明](https://github.com/shi-de/MatrixStudio/blob/main/docs/legacy-migration.md)。完整替换时不可仅替换 EXE。

## 保持不变

文字与逐字调参、图片处理与像素工具、OLED 自由布局、字节检查与嵌入式数组导出、动画与软件刷新预览、工程草稿、主题和自愿支持入口保持不变。源版本与 Windows EXE 元数据同步为 1.0.2。动画与刷新仅为软件模拟；包内不分发字体文件。

仓库：[shi-de/MatrixStudio](https://github.com/shi-de/MatrixStudio) · [使用指南](https://github.com/shi-de/MatrixStudio/blob/main/docs/v3-user-guide.md) · [问题反馈](https://github.com/shi-de/MatrixStudio/issues)
