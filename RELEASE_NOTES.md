# MatrixStudio v3.0.2｜图片适配与主题设置

为单色 OLED 制作文字、图标和界面资源，支持逐字调参、点阵编辑、自由布局与嵌入式数组导出。

## 本次更新

- 导入大图时默认按比例完整缩入当前 OLED，小图不放大。128×64 OLED 上，1536×1536 图片默认 64×64；原图保留，后续仍可手动改基础尺寸，已有工程不重算。
- 新增跟随系统、浅色和深色外观，紫、蓝、绿、橙、粉预设及自定义强调色。可实时预览，应用保存、取消恢复；设置仅存本机，不影响点阵和导出。
- 重做关于与更新区域，显示检查状态、已知最新版本和上次成功时间，发布说明可读、当前说明离线可看。
- 无需登录或 Token：更新检查共享缓存与请求，支持条件查询和退避，公开 API 受限时使用本仓库官方 Releases 入口。网络失败不会清空已知版本。
- 更新图标为中心留白的柔和紫色分段环，覆盖窗口、任务栏及正式 EXE。

## 下载与更新

下载 **MatrixStudio-3.0.2-win64.zip**，完整解压后运行 **MatrixStudio/MatrixStudio.exe**。保留 `_internal`、README、发布说明及许可证文件。发布页提供外部 **SHA256SUMS.txt**。

3.0.1 在更新查询成功时可使用关于窗口的一键更新；若旧版遇到 GitHub 公共 API 限流，请手动下载完整包。自动更新会检查工程保存、验证 SHA-256、安全解压，退出后替换并重启；失败恢复旧安装。

仓库：[shi-de/MatrixStudio](https://github.com/shi-de/MatrixStudio) · [使用指南](https://github.com/shi-de/MatrixStudio/blob/main/docs/v3-user-guide.md) · [问题反馈](https://github.com/shi-de/MatrixStudio/issues)

---

## 历史版本

# MatrixStudio v3.0.1｜面板显示与在线更新

为单色 OLED 制作文字、图标和界面资源，支持逐字调参、点阵编辑、自由布局与嵌入式数组导出。

## 本次更新

- 扩大资源导航与检查器的默认显示比例，减少文本框和分组标题截断；已保存的面板位置继续生效。
- 关于窗口展示当前版本、联网查询的最新正式版与更新内容。
- 支持点击一键更新：下载 Windows 完整包、验证 SHA-256，并在退出程序后安装；保留可回滚的旧版目录。更新完成后可查看本次改动。

## 下载与运行

下载 **MatrixStudio-3.0.1-win64.zip**，完整解压后运行 **MatrixStudio/MatrixStudio.exe**，无需安装 Python。请保留同目录的 `_internal`、说明和许可证文件。

仓库：[shi-de/MatrixStudio](https://github.com/shi-de/MatrixStudio) · [使用指南](https://github.com/shi-de/MatrixStudio/blob/main/docs/v3-user-guide.md) · [问题反馈](https://github.com/shi-de/MatrixStudio/issues)

---

## 3.0.0 历史发布说明

# MatrixStudio v3.0.0｜首个正式版本

为单色 OLED 制作文字、图标和界面资源，支持逐字调参、点阵编辑、自由布局与嵌入式数组导出。

## 下载与运行

下载 **MatrixStudio-3.0.0-win64.zip**，完整解压后运行 **MatrixStudio/MatrixStudio.exe**，无需安装 Python。请保留同目录的 `_internal`、说明和许可证文件。

仓库：[shi-de/MatrixStudio](https://github.com/shi-de/MatrixStudio) · [使用指南](https://github.com/shi-de/MatrixStudio/blob/main/docs/v3-user-guide.md) · [问题反馈](https://github.com/shi-de/MatrixStudio/issues)

## 主要功能

- **文字与逐字参数**：本地字体取模，字号、单元、基线、偏移及效果调节，支持逐字继承与独立设置。
- **图片与像素工具**：图片尺寸、裁剪、旋转、镜像及黑白效果处理；画笔、橡皮、选区和几何工具编辑点阵。
- **OLED 自由布局**：共享元素库、多次放置、拆字、位置、对齐、分布、层级、编组及撤销重做。
- **字节检查与导出**：独立资源、整页、部件和资源包输出，提供 C51 输出及 u8g2 转换入口。
- **动画与刷新预览**：渐显、闪烁、滑入，以及整屏／分页／tile 的软件刷新过程。
- **工程与草稿**：保存参数、布局和手工像素；工作区切换保留草稿，应用后可一次撤销，支持参数预设与旧项目迁移。

## 交互体验

应用共享文字、创建成功或取消后自动返回布局；高级编辑成功应用或取消后关闭窗口，失败时保留草稿。数值控件防止滚轮误改，页面仍可滚动；基线、偏移等滑轨随单元尺寸变化，已有合法大值保持可用。图片及拆字使用简短名称。

## 验证与使用范围

- V3、关于及更新相关回归通过；本轮广范围离屏执行 1093 项通过，另一个旧界面焦点用例在 Windows 原生平台复测通过。
- 覆盖 850×560 工作台与 150% Qt 缩放；正式冻结 EXE 在 Windows 原生 100%／150% 缩放下的启动、正式版本标识、导航及静态输出烟测均通过。
- 动画与刷新仅为软件模拟，不代表硬件时序。导出的数组需配合目标工程的显示函数，软件不提供 OLED 初始化或 I²C/SPI 驱动。
- u8g2 需用户提供本地转换器；不捆绑字体文件。Keil 目标编译、MCU/OLED 实屏和干净 Windows 安装尚未验证。

源码采用 MIT 许可证，运行依赖的许可证随完整包附带。

## SHA-256

`a96a8ba39ed2ae282214cd9f00c2e90ae01d4b638b4421415aef071c31d3ba18  MatrixStudio-3.0.0-win64.zip`
