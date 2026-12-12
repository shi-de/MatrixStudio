# MatrixStudio v1.0.1｜版本提示修正版

v1.0.0 是 MatrixStudio 初始正式版；v1.0.1 修复旧发行信息在关于与更新界面的残留，不改变工程格式、点阵数据或导出行为。

## 本次修复

- 关于窗口移除旧发行迁移的常驻提示，改为当前安装的完整包更新、校验与回滚说明。
- 自动清除已退役发行的更新缓存，包括旧版本、发布说明、ETag 和等待时间；离线时不再把它们显示为可用更新。
- API 与官方网页回退均拒绝已退役发行；未来合法正式版继续正常比较，不限制版本主号。
- 清理过时发行文档、本地旧发行标签和旧包；保留初始正式版作为回滚依据、兼容源码与用户数据。

## 下载与更新

从[官方发布页](https://github.com/shi-de/MatrixStudio/releases/latest)下载 **MatrixStudio-1.0.1-win64.zip**，使用同页外部 **SHA256SUMS.txt** 核对 ZIP 的 SHA-256。保存工程并退出程序后，完整解压并替换程序目录，**不可仅替换 EXE**；保留 `_internal`、说明和许可证文件，无需安装 Python。

v1.0.0 可检查并更新到本版。早期旧安装可能无法自动发现当前发行系列，必须手动下载、校验和完整替换；具体原因及步骤见[旧安装手动迁移说明](https://github.com/shi-de/MatrixStudio/blob/main/docs/legacy-migration.md)。

## 保持不变

文字与逐字调参、图片处理与像素工具、OLED 自由布局、字节检查与嵌入式数组导出、动画与软件刷新预览、工程草稿、主题和自愿支持入口均保持首版功能。源版本与 Windows EXE 元数据同步为 1.0.1。

动画与刷新仅为软件模拟，不代表硬件时序。u8g2 转换器由用户本地提供；包内不分发字体文件。MCU/OLED 实屏与干净 Windows 安装仍未验证。

仓库：[shi-de/MatrixStudio](https://github.com/shi-de/MatrixStudio) · [使用指南](https://github.com/shi-de/MatrixStudio/blob/main/docs/v3-user-guide.md) · [问题反馈](https://github.com/shi-de/MatrixStudio/issues)
