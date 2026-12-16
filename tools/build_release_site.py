"""Build the public, ordinary-user guide from the maintained Markdown source."""
from __future__ import annotations

import argparse
from pathlib import Path

from markdown_it import MarkdownIt

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent


def build(output: Path) -> None:
    source = (ROOT / "docs" / "06-user-guide.md").read_text(encoding="utf-8")
    md = MarkdownIt("commonmark", {"html": False, "linkify": True})
    tokens = md.parse(source)
    toc: list[tuple[str, str]] = []
    major = 0
    minor = 0
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or token.tag not in {"h2", "h3"}:
            continue
        if token.tag == "h2":
            major += 1
            minor = 0
            anchor = f"section-{major}"
        else:
            minor += 1
            anchor = f"section-{major}-{minor}"
        token.attrSet("id", anchor)
        if token.tag == "h2":
            title = tokens[index + 1].content
            toc.append((anchor, title))
    article = md.renderer.render(tokens, md.options, {})
    article = article.replace(
        "<p>File Governance 是一个在这台电脑上运行的文件与磁盘管理工具。它先帮你了解空间用在哪里、为什么持续增长，再由你决定怎样整理。没有你的明确许可，它不会移动、隔离、回收或删除文件。</p>",
        '<div class="guide-intro"><p>File Governance 先帮你了解空间用在哪里、为什么持续增长，再由你决定怎样整理。<strong>没有你的明确许可，它不会移动、隔离、回收或删除文件。</strong></p></div>',
        1,
    )
    toc_html = "\n".join(f'<a href="#{anchor}">{title}</a>' for anchor, title in toc)
    download = args.download
    html = TEMPLATE.replace("__TOC__", toc_html).replace("__ARTICLE__", article).replace("__DOWNLOAD__", download)
    output.write_text(html, encoding="utf-8")


TEMPLATE = r'''<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta name="description" content="File Governance 普通用户使用指南：安装、磁盘风险、空间分析、缓存规划、清理授权、恢复、备份与常见问题。">
  <meta name="theme-color" content="#123c31">
  <title>普通用户使用指南｜File Governance</title>
  <link rel="icon" href="favicon.svg" type="image/svg+xml">
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <a class="skip-link" href="#guide-content">跳到指南正文</a>
  <header class="site-header guide-header">
    <div class="container header-inner">
      <a class="brand" href="index.html" aria-label="返回 File Governance 首页"><span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 32 32"><path d="M5 9.5h8l2.4 3H27v11.2a3.3 3.3 0 0 1-3.3 3.3H8.3A3.3 3.3 0 0 1 5 23.7V9.5Z"/><path d="M5 13h22M11 5h10a3 3 0 0 1 3 3v1.5"/></svg></span><span><strong>File Governance</strong><small>文件与磁盘管理</small></span></a>
      <nav class="header-nav" aria-label="指南导航"><a href="index.html#features">产品能力</a><a href="index.html#safety">安全原则</a><a href="guide.html" aria-current="page">使用指南</a></nav>
      <a class="button button-small button-outline header-download" href="__DOWNLOAD__">下载软件</a>
    </div>
  </header>
  <main>
    <section class="guide-hero"><div class="container"><div class="breadcrumb"><a href="index.html">首页</a> / 普通用户使用指南</div><span class="guide-version">适用于版本 0.1.0</span><h1>普通用户使用指南</h1><p>从安装和第一次扫描开始，逐步了解磁盘风险、空间分析、缓存规划、文件处理与恢复。无需技术基础。</p></div></section>
    <div class="container guide-layout">
      <aside class="guide-sidebar" aria-label="章节目录"><h2>本指南目录</h2><nav class="guide-toc">__TOC__</nav><p class="guide-help">建议第一次使用时先阅读第 1～4 章。需要处理文件前，请完整阅读第 9～12 章。</p></aside>
      <details class="guide-toc-mobile"><summary>选择要阅读的章节</summary><nav class="guide-toc">__TOC__</nav></details>
      <article class="guide-article" id="guide-content">__ARTICLE__<footer class="guide-footer-note">File Governance 0.1.0 · 本指南与安装包中的说明保持一致。页面最后更新：2026 年 12 月。</footer></article>
    </div>
  </main>
  <a class="back-top" href="#guide-content" aria-label="回到指南开头" title="回到指南开头">↑</a>
</body>
</html>
'''


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", default="__DOWNLOAD__", help="Public installer URL")
    parser.add_argument("--output", type=Path, default=WORKSPACE / "app" / "guide.html")
    args = parser.parse_args()
    if args.download == "__DOWNLOAD__":
        args.download = "../file-governance/dist/installer/File-Governance-Setup.exe"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    build(args.output)
    print(f"Built {args.output}")
