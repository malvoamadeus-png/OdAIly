import { useState, type FormEvent } from 'react';
import { AlertTriangle, CheckCircle2, Send } from 'lucide-react';
import { publishEmergencyBrief, type EmergencyPublishResult } from './xCaptureStore';
import './emergencyPublish.css';

const TITLE_LIMIT = 300;
const CONTENT_LIMIT = 20000;

export default function EmergencyPublishPanel() {
  const [title, setTitle] = useState('');
  const [content, setContent] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<EmergencyPublishResult | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!title.trim() || !content.trim() || submitting) return;
    setSubmitting(true);
    setError('');
    setResult(null);
    try {
      const response = await publishEmergencyBrief(title, content);
      setResult(response);
      if (!response.dry_run) {
        setTitle('');
        setContent('');
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="emergencyPublishPanel">
      <div className="emergencyPublishCard">
        <header className="emergencyPublishHeader">
          <div>
            <span className="emergencyPublishEyebrow">AI QUALITY CENTER</span>
            <h2>紧急发布台</h2>
            <p>提交标题和正文，服务端会先按编写者2规则整理，再发送直发请求。</p>
          </div>
        </header>

        <div className="emergencyPublishWarning" role="note">
          <AlertTriangle size={19} aria-hidden="true" />
          <p>
            点击“发布”后会立即调用 Push Data API，设置 <code>isPublish=true</code>、<code>isPush=false</code>。
            这项人工发布会绕过主流水线的发布者规则判定，请提交前核对内容。
          </p>
        </div>

        <form className="emergencyPublishForm" onSubmit={submit}>
          <label>
            <span>标题</span>
            <input
              required
              maxLength={TITLE_LIMIT}
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="输入快讯标题"
              autoComplete="off"
            />
            <small>{title.length.toLocaleString()} / {TITLE_LIMIT.toLocaleString()}</small>
          </label>
          <label>
            <span>内容</span>
            <textarea
              required
              maxLength={CONTENT_LIMIT}
              rows={16}
              value={content}
              onChange={(event) => setContent(event.target.value)}
              placeholder="输入快讯正文，可按段落换行"
            />
            <small>{content.length.toLocaleString()} / {CONTENT_LIMIT.toLocaleString()}</small>
          </label>
          <div className="emergencyPublishActions">
            <span>编写者2将整理正文前缀、空格和段尾标点。</span>
            <button
              className="emergencyPublishButton"
              type="submit"
              disabled={submitting || !title.trim() || !content.trim()}
            >
              <Send size={16} aria-hidden="true" />
              {submitting ? '发布中…' : '发布'}
            </button>
          </div>
        </form>

        {error && <div className="emergencyPublishFeedback error" role="alert">{error}</div>}
        {result && (
          <section className={result.dry_run ? 'emergencyPublishFeedback dryRun' : 'emergencyPublishFeedback success'} aria-live="polite">
            <div className="emergencyPublishResultHeading">
              {result.dry_run ? <AlertTriangle size={17} /> : <CheckCircle2 size={17} />}
              <strong>{result.dry_run ? '演练模式：未实际发布' : '直发请求已成功'}</strong>
              {result.status_code !== null && <span>HTTP {result.status_code}</span>}
            </div>
            <details>
              <summary>查看编写者2定稿</summary>
              <strong>{result.title}</strong>
              <p>{result.content}</p>
            </details>
            {result.response_text && (
              <details>
                <summary>查看 API 回执</summary>
                <pre>{result.response_text}</pre>
              </details>
            )}
          </section>
        )}
      </div>
    </section>
  );
}
