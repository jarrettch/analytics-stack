import { marked } from "marked";

export type StoryBlock =
  | { type: "html"; html: string }
  | { type: "scroll"; chart: string; steps: string[] };

export interface Story {
  title: string;
  blocks: StoryBlock[];
  /** True while the text still has [YOU: ...] notes in it. */
  isDraft: boolean;
}

/**
 * Turns a story's Markdown into blocks. A fenced code block opened with
 * "scroll <chart>" becomes a chart, with one paragraph per scroll step.
 */
export function parseStory(markdown: string): Story {
  let title = "";
  const blocks: StoryBlock[] = [];

  for (const token of marked.lexer(markdown)) {
    if (token.type === "heading" && token.depth === 1 && !title) {
      title = token.text;
    } else if (token.type === "code" && token.lang?.startsWith("scroll ")) {
      blocks.push({
        type: "scroll",
        chart: token.lang.slice("scroll ".length).trim(),
        steps: token.text.split(/\n\s*\n/).map((step: string) => step.trim()),
      });
    } else {
      const html = marked.parser([token]);
      const last = blocks.at(-1);
      if (last?.type === "html") last.html += html;
      else blocks.push({ type: "html", html });
    }
  }
  if (!title) throw new Error("Story has no title");
  return { title, blocks, isDraft: markdown.includes("[YOU") };
}
