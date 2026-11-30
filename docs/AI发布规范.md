# 6S Journal：AI 文章上传规范

## 通道边界

AI 只做三件事：生成结构化 Markdown、上传配图、创建 **Draft Pull Request（待审核草稿 PR）**。AI 不合并 PR、不直接写 `main`、不触发公开发布、不接触部署密钥。

人工后台与 AI 使用同一份 front matter 和正文校验。公开构建发生在人工审核合并之后，仍由现有 GitHub Actions 完成。

## 最小 Markdown 模板

```markdown
---
title: "English article title between 10 and 90 characters"
description: "An English summary between 50 and 170 characters for search and article listings."
date: 2026-11-30
category: Parents Ask
tags:
  - axial length
  - follow-up
status: draft
language: en
references:
  - title: "A relevant source"
    url: "https://doi.org/example"
---

## First section

Write the English body in Markdown. Start headings at level two. Do not use raw HTML.
```

字段限制：

- 文件名：`^[a-z0-9]+(?:-[a-z0-9]+)*\.md$`。
- `category` 只能是 `Parents Ask`、`Research`、`Case Notes`、`6S Method`、`Clinic Updates`。
- `tags` 为 1–8 项；`references` 最多 20 条，必须使用 HTTPS。
- AI 文件必须为 `status: draft`，且没有 `reviewed_by`、`reviewed_on`。
- 正文不得含一级标题、原始 HTML、儿童真实姓名或原始检查表。
- 图片路径只能是 `/images/journal/安全文件名.webp`（也支持 png、jpg、jpeg）。
- 红光内容必须包含 `not FDA-cleared in the US` 和 `professional guidance and monitoring`；阿托品必须包含 `prescription-only` 和 `physician guidance`。
- 禁止治愈、逆转近视、保证疗效、旧版 6S 模块名称和 Amazon 联盟标签。

## 本地校验

```bash
python3 scripts/ai_submit.py validate path/to/article.md
```

## 创建待审核 PR

由已获授权的 AI 运行环境执行。GitHub Token 只存在于该环境的 `GITHUB_TOKEN` 变量中，不写入仓库、网页、文章或聊天记录。

```bash
export GITHUB_TOKEN='由有权限的本地环境自行配置，不要发给网站'
python3 scripts/ai_submit.py submit path/to/article.md \
  --repo linco1823-6smyopia/6smyopia-site \
  --image path/to/cover.webp
```

没有 Token 或只想让 AI 检查提交内容时：

```bash
python3 scripts/ai_submit.py submit path/to/article.md --dry-run
```

配图可以重复写 `--image`。正文中必须引用对应 `/images/journal/文件名`。脚本会移除图片 EXIF 元数据并将最长边缩至 1600px。

## 人工审核与公开

1. 在 GitHub 打开 AI 创建的 Draft PR，阅读完整文章和参考文献。
2. 林荣霖本人审核后，将 `status` 改为 `published`，填写 `reviewed_by: Linco Lin` 和 `reviewed_on`。
3. 标记 PR Ready for review 并合并到 `main`。
4. Actions 自动校验并生成 `/journal/<slug>/`、文章中心、首页 Latest、全站搜索和 sitemap。
5. 校验失败会停止部署，不会把不合规文章或草稿公开。
