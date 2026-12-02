import { micromark } from "micromark";
import { gfm, gfmHtml } from "micromark-extension-gfm";
import { useMemo } from "react";
import { cn } from "../lib/cn";

/**
 * Markdown as HTML that is safe to put on the page.
 *
 * micromark escapes raw HTML and drops `javascript:` and other unsafe links. On
 * top of that, images become their alt text, so opening a notebook never makes
 * the browser fetch something from another site, and links open in a new tab
 * without handing the page over.
 */
export function renderMarkdown(source: string): string {
  const html = micromark(source, { extensions: [gfm()], htmlExtensions: [gfmHtml()] });
  if (typeof document === "undefined") return html;
  const template = document.createElement("template");
  template.innerHTML = html;
  for (const image of Array.from(template.content.querySelectorAll("img"))) {
    const text = document.createElement("span");
    text.className = "st-image";
    text.textContent = image.getAttribute("alt")?.trim() || "image";
    image.replaceWith(text);
  }
  for (const link of Array.from(template.content.querySelectorAll("a"))) {
    link.setAttribute("target", "_blank");
    link.setAttribute("rel", "noopener noreferrer");
  }
  for (const box of Array.from(template.content.querySelectorAll("input"))) {
    box.setAttribute("disabled", "");
  }
  return template.innerHTML;
}

/** Rendered Markdown, styled with the design tokens. */
export function Markdown({ source, className }: { source: string; className?: string }) {
  const html = useMemo(() => renderMarkdown(source), [source]);
  return (
    <div
      className={cn("st-prose", className)}
      // biome-ignore lint/security/noDangerouslySetInnerHtml: renderMarkdown escapes raw HTML and strips images
      dangerouslySetInnerHTML={{ __html: html }}
    />
  );
}
