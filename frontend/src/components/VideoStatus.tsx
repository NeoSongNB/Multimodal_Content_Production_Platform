const labels: Record<string, string> = {
  pending: '排队中', processing: '准备音频', transcribing: '语音转录',
  analyzing: '分析中', saving_results: '保存片段', completed: '片段已就绪', failed: '失败',
};

export default function VideoStatus({ status }: { status: string }) {
  const tone = status === 'completed' ? 'green' : status === 'failed' ? 'red' : status === 'pending' ? 'neutral' : 'indigo';
  return <span className={'status-pill ' + tone}><i aria-hidden="true" />{labels[status] ?? status}</span>;
}
