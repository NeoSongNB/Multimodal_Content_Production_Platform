import Markdown from 'react-markdown';
import type { Components } from 'react-markdown';

const articleElements: Components = {
  h1: ({ children }) => <h3>{children}</h3>,
  h2: ({ children }) => <h4>{children}</h4>,
  h3: ({ children }) => <h4>{children}</h4>,
  // Keep the alt text without fetching images embedded by a generated draft.
  img: ({ alt }) => alt ? <span>{alt}</span> : null,
};

export default function ArticleBody({ text }: { text: string }) {
  return (
    <div className="article-body">
      <Markdown components={articleElements} skipHtml>{text}</Markdown>
    </div>
  );
}
