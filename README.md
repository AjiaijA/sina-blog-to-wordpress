# 新浪博客文章备份、隐藏文章核对与 WordPress 迁移工具

这是一套面向个人资料抢救与迁移的 Python 工具，用于：

1. 把自己有权访问的新浪博客文章保存为本地 HTML；
2. 比较“公开访问”和“本人登录访问”的文章索引，找出仅本人可见的文章；
3. 将确认无误的本地 HTML 预演或导入 WordPress。

项目来自 2025 年的个人迁移脚本，已于 **2026-08-06** 重新审计和实测。公共新浪博客抓取链当天仍然可用；登录 Cookie 会过期，工具现在会识别常见的失效情况，不再把登录页误存为文章。

> 仅用于备份你自己的内容，或你已经取得明确授权的内容。请遵守网站条款、著作权规则和合理的请求频率。工具不会绕过访问控制。

## 下载

推荐从 [GitHub Releases](https://github.com/AjiaijA/sina-blog-to-wordpress/releases/latest) 下载最新的 `sina-blog-to-wordpress-*.zip`，解压后再使用。不要直接在压缩包内运行脚本。

也可以在 GitHub 仓库页面点击 **Code → Download ZIP**。

## 一、准备环境（Windows）

需要 Python 3.10 或更高版本。打开 PowerShell，进入解压目录：

```powershell
cd "C:\你解压后的目录\sina-blog-to-wordpress"
python -m venv .venv
Set-ExecutionPolicy -Scope Process Bypass
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

以后重新使用时，只需进入该目录并激活环境：

```powershell
cd "C:\你解压后的目录\sina-blog-to-wordpress"
.\.venv\Scripts\Activate.ps1
```

## 二、备份公开文章

先确认自己的新浪博客 UID。旧版列表地址通常形如：

```text
https://blog.sina.com.cn/s/articlelist_1234567890_0_1.html
```

其中 `1234567890` 是示例 UID；请换成你自己的数字 UID。执行：

```powershell
python .\sina_crawler.py `
  --uid 1234567890 `
  --outdir .\sina_public `
  --start 1 --end 8
```

输出包括：

- `sina_public\blog_*.html`：文章原始 HTML；
- `sina_public\index.json`：文章 ID、地址、标题和日期索引。

建议先用 `--end 1` 测试第一页。默认请求间隔为 1 秒，请勿为了追求速度而高频访问。

## 三、获取并保存登录 Cookie

Cookie 相当于临时登录凭据。拿到它的人可能在有效期内冒用你的登录状态，因此必须像密码一样保护。

不建议安装来历不明的“Cookie 导出”扩展。Chrome 自带开发者工具即可：

1. 在 Chrome 中登录新浪博客，打开自己登录后才能看到的博客列表页；
2. 按 `F12`，选择 **Network（网络）**；
3. 刷新页面；
4. 在请求列表中选择列表页自身的 `document` 请求；
5. 打开 **Headers（标头）→ Request Headers（请求标头）**；
6. 找到 `Cookie:`，只复制冒号后面的完整值；
7. 用记事本保存为一行纯文本，例如：

   ```text
   C:\sina2wp-secrets\sina_cookie.txt
   ```

不要把 `Cookie:` 这几个字写进文件。不要截图、发邮件、粘贴到聊天中，也不要把文件放入公开仓库。Chrome 官方的 Network 面板说明可参考 [Chrome DevTools Network reference](https://developer.chrome.com/docs/devtools/network/reference/)。

以下方法不可靠：

- 在控制台运行 `document.cookie`：它看不到 `HttpOnly` Cookie，所得内容可能不完整；
- 把 Cookie 直接写在 PowerShell 命令中：可能进入命令历史或进程列表；
- 使用已经保存数月的 Cookie：通常早已失效。

## 四、以登录视角抓取

```powershell
python .\sina_crawler.py `
  --uid 1234567890 `
  --outdir .\sina_owner `
  --start 1 --end 8 `
  --cookie-file "C:\sina2wp-secrets\sina_cookie.txt"
```

Cookie 不会写入 HTML 或 `index.json`。如果脚本报告 Cookie 可能失效或新浪已限制登录态旧列表接口，请先重新获取 Cookie 后复测。2026-08-06 的实测中，旧 Cookie 访问登录态列表会跳转登录页，因此“自动生成新的登录索引”目前属于受限功能；已有的登录索引仍可用于后续差集核对。

也可以把 Cookie 放入当前 PowerShell 会话的临时环境变量：

```powershell
$env:SINA_COOKIE = Get-Content "C:\sina2wp-secrets\sina_cookie.txt" -Raw
python .\sina_crawler.py --uid 1234567890 --outdir .\sina_owner --start 1 --end 8 --cookie-env SINA_COOKIE
Remove-Item Env:SINA_COOKIE
```

## 五、去重与查找隐藏文章

新抓取器本身会按文章 ID 维护索引，通常无需再次去重。如果处理旧索引，可运行：

```powershell
python .\dedup_index.py `
  --input .\sina_owner\index.json `
  --output .\sina_owner\index_clean.json
```

先只生成差集清单，不读取 Cookie、不下载正文：

```powershell
python .\find_hidden.py `
  --public-index .\sina_public\index.json `
  --owner-index .\sina_owner\index.json `
  --outdir .\sina_hidden
```

检查 `hidden_only.csv` 和 `hidden_only.json` 后，先尝试通过公开直链下载。历史上从列表中消失的文章，有些仍能通过原始文章地址直接访问：

```powershell
python .\find_hidden.py `
  --public-index .\sina_public\index.json `
  --owner-index .\sina_owner\index.json `
  --outdir .\sina_hidden `
  --download
```

如果公开直链返回登录页或不含可识别正文，再增加：

```powershell
--cookie-file "C:\sina2wp-secrets\sina_cookie.txt"
```

脚本会验证返回内容；如果仍然不是文章正文，就会停止，避免产生假的“成功备份”。

## 六、配置 WordPress

WordPress 推荐使用“应用密码”，不要把后台主密码交给脚本。WordPress 官方资料：

- [REST API Authentication](https://developer.wordpress.org/rest-api/using-the-rest-api/authentication/)
- [Application Passwords Integration Guide](https://make.wordpress.org/core/2020/11/05/application-passwords-integration-guide/)

在 WordPress 后台进入 **用户 → 个人资料 → 应用密码**，创建一个只用于本次迁移的密码。迁移完成后可以撤销它。

复制示例配置到仓库之外：

```powershell
New-Item -ItemType Directory -Force "C:\sina2wp-secrets" | Out-Null
Copy-Item .\examples\wp_import_config.txt.sample "C:\sina2wp-secrets\wp_import_config.txt"
notepad "C:\sina2wp-secrets\wp_import_config.txt"
```

填写：

```text
WP_BASE=https://你的站点地址
WP_USER=你的WordPress用户名
WP_APP_PASSWORD=你的应用密码
DEFAULT_CATEGORY_SLUG=timemachine
DEFAULT_CATEGORY_NAME=时光机
```

只验证连接和应用密码，不写入内容：

```powershell
python .\wp_import.py `
  --config "C:\sina2wp-secrets\wp_import_config.txt" `
  --check-auth
```

## 七、先预演，再导入草稿

不加 `--apply` 时，脚本只解析本地文件，不连接或写入 WordPress：

```powershell
python .\wp_import.py `
  --indir .\sina_hidden\downloads `
  --pattern "blog_*.html" `
  --limit 3
```

请核对标题、日期和 slug。日期无法识别时，脚本会报错，不会偷偷使用今天的日期。必要时可以为一批文件明确指定兜底日期：

```powershell
python .\wp_import.py --indir .\sina_hidden\downloads --limit 3 --fallback-date "2010-05-27 09:53"
```

确认预演正常后，实际写入 WordPress 草稿：

```powershell
python .\wp_import.py `
  --indir .\sina_hidden\downloads `
  --pattern "blog_*.html" `
  --limit 3 `
  --config "C:\sina2wp-secrets\wp_import_config.txt" `
  --apply `
  --status draft `
  --report "C:\sina2wp-secrets\import_report.json"
```

在 WordPress 后台逐篇检查正文、图片、日期和分类。建议始终先导入草稿。若确实要由脚本立即公开，必须同时明确提供两个参数：

```powershell
--status publish --confirm-publish
```

## 八、隐私边界

公开仓库和发布包只包含程序、测试、示例配置和文档，不包含：

- 真实 Cookie；
- WordPress 用户名、应用密码或站点私密配置；
- 抓取到的 HTML、索引、隐藏文章清单和导入报告；
- 用户文章、图片、日志及浏览器缓存；
- 本项目开发过程中使用的真实 UID、邮箱或个人路径。

`.gitignore` 已排除常见敏感文件，但它不能代替人工检查。发布前仍应运行：

```powershell
python .\privacy_check.py .
```

更多说明见 [SECURITY.md](SECURITY.md)。

## 九、当前兼容性与限制

- 2026-08-06 实测：新浪旧博客公开列表页和文章页仍能抓取；
- 登录视角取决于新浪当前会话 Cookie，Cookie 的名称和有效期由新浪控制；2026-08-06 实测登录态旧列表接口会跳转登录页；
- 历史差集中的 47 篇文章目前都能在不使用 Cookie 的情况下通过直接地址下载；“未出现在公开列表”不等于“正文一定需要登录”；
- 新浪可能随时修改 HTML 结构、限流或关闭旧接口；
- WordPress 端要求 REST API 可用，并允许应用密码认证；
- 外部图片可能已失效、防盗链或超过站点上传限制；失败时脚本会告警并保留原地址；
- 对不可信 HTML 使用导入器前请人工检查。工具会删除脚本、表单、iframe 等主动内容，并拒绝从本机/内网地址抓取图片。

## 十、命令帮助与测试

```powershell
python .\sina_crawler.py --help
python .\find_hidden.py --help
python .\wp_import.py --help
python -m unittest discover -s tests -v
```

原始项目介绍：[新浪博客文章迁移与隐藏文章提取操作手册](https://ajia.site/blog/2025/09/15/sina2wp_hidden_2025/)。
