const paths = {
  studio: 'M4 4h16v16H4zM4 10h16m-6 0v10',
  video: 'M15 10l5-3v10l-5-3M4 6h11v12H4z',
  play: 'm9 5 11 7-11 7z',
  assets: 'M3 7h18v13H3zM3 7l2-3h6l2 3M8 15l3-3 2 2 2-2 3 3',
  folder: 'M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z',
  chevron: 'm9 6 6 6-6 6',
  list: 'M8 6h12M8 12h12M8 18h12M4 6h.01M4 12h.01M4 18h.01',
  grid: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
  article: 'M6 3h8l4 4v14H6zM14 3v5h4M9 12h6m-6 4h6',
  upload: 'M12 16V4m-4 4 4-4 4 4M5 16v4h14v-4',
  plus: 'M12 5v14M5 12h14',
  back: 'm11 6-6 6 6 6m-6-6h14',
  copy: 'M8 16H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v2m-6 12h8a2 2 0 0 0 2-2v-8a2 2 0 0 0-2-2h-8a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2z',
  check: 'm5 12 4 4L19 6',
  download: 'M12 4v12m-4-4 4 4 4-4M5 16v4h14v-4',
} as const;

export default function StudioIcon({ name }: { name: keyof typeof paths }) {
  return (
    <svg aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round" focusable="false">
      <path d={paths[name]} />
    </svg>
  );
}
