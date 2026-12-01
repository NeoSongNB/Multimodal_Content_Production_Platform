import type { TranscriptSegment } from '../services/api';
import type { TaskClip } from '../types/task';
import { formatClipTime, groupTranscriptByClip } from '../utils/clipTime';

function TranscriptLines({ lines }: { lines: TranscriptSegment[] }) {
  return <ol className="transcript">
    {lines.map((line, index) => <li key={index}>
      <time>{formatClipTime(line.start)}</time>
      <p>{line.text}</p>
    </li>)}
  </ol>;
}

export default function ClipTranscript({ transcript, clips, videoStartOffset }: {
  transcript: TranscriptSegment[];
  clips: TaskClip[];
  videoStartOffset: number;
}) {
  const { groups, unassigned } = groupTranscriptByClip(transcript, clips, videoStartOffset);
  if (!groups.length) return <TranscriptLines lines={unassigned} />;

  return <div className="transcript-groups">
    {groups.map(({ clip, range, lines }, index) => (
      <details className="transcript-group" key={clip.id} open={index === 0}>
        <summary>
          <strong>{clip.title}</strong>{' '}
          <span className="time-range">{formatClipTime(range.startTime)} – {formatClipTime(range.endTime)}</span>
        </summary>
        {lines.length ? <TranscriptLines lines={lines} /> : <p className="muted">此片段暂无转录文字。</p>}
      </details>
    ))}
    {unassigned.length > 0 && <details className="transcript-group">
      <summary><strong>未归入候选片段</strong></summary>
      <TranscriptLines lines={unassigned} />
    </details>}
  </div>;
}
