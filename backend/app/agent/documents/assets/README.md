# 校徽图片

这里是通用的占位校徽 `school_logo.png`（中性蓝环 + 「校」字），生成 Word 扉页与 PPT 左上角贴图时使用。

- 文件名必须是 `school_logo.png`
- 建议用透明背景的 PNG，宽度 600px 以上；替换成实际学校的校徽即可
- 删掉这个文件也不会报错：扉页会自动改用 `APP_SCHOOL_NAME` 配置的校名文字
- 运行时会生成 `school_logo_alpha.png`（去白底版本），已在 `.gitignore` 中排除，不用提交
