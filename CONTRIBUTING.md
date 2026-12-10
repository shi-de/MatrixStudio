# 参与开发

MatrixStudio 使用 Python、PySide6、Pillow 和 FreeType。源码采用 MIT 许可证。

## 开发环境

```powershell
python -m pip install -e ".[dev]"
$env:PYTHONPATH = (Resolve-Path .\src).Path
.\start.ps1
```

## 检查与构建

```powershell
$env:QT_QPA_PLATFORM = 'offscreen'
python -m pytest -q tests -k 'v3_ or test_about or test_updates'
$env:QT_QPA_PLATFORM = 'windows'
powershell -ExecutionPolicy Bypass -File .\build-v3-preview.ps1 -Release -OutputSubdirectory matrixstudio-dev-check
```

构建输出目录必须全新。请完整保留发行文件夹，并在 Windows 原生 100% 与 150% 缩放下检查冻结程序。第三方转换器与解码器测试需另行配置本地工具路径。

## 修改原则

- 文字、图片和工程处理保持本地运行，不提交用户资源、字体、转换器、赞助资料或构建缓存。
- 草稿在明确应用前不修改文档；撤销、来源身份和手工像素冲突处理应保持一致。
- 导出数据需保持实际字节与预览一致；动画和刷新只能表述为软件模拟。
- `src/fontstudio/v3` 为当前数据与生成模型，`ui/v3_*` 为当前工作台。其余模块包含共用算法及旧格式兼容代码，删除前需检查依赖。
- Pull Request 请说明具体行为变化与实际执行的测试。实屏、Keil 和干净系统检查应与自动化结果分别记录。
