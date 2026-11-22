import {
  createContext, useCallback, useContext, useEffect, useMemo, useRef, useState,
} from 'react';
import type { FormEvent, ReactNode } from 'react';
import type { z } from 'zod';
import {
  ApiError, auditPageSchema, createdTokenSchema, errorMessage, formatTime,
  jobDetailSchema, jobsSchema, request, sessionSchema, statusSchema,
  tokensSchema, tokenState, updatedSchema,
} from './api';
import type { AccessToken, AgentStatus, AuditPage, Job, Permission, TokenPolicy } from './api';
import Monitoring from './Monitoring';

type Call = <T>(path: string, schema: z.ZodType<T>, init?: RequestInit) => Promise<T>;
const ApiContext = createContext<Call | null>(null);
function useApi(): Call {
  const api = useContext(ApiContext);
  if (!api) throw new Error('Administrator session is required');
  return api;
}

function useResource<T>(load: (signal: AbortSignal) => Promise<T>, interval?: number) {
  const [data, setData] = useState<T>();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((value) => value + 1), []);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function run() {
      setLoading(true);
      try {
        const result = await load(controller.signal);
        if (!controller.signal.aborted) { setData(result); setError(''); }
      } catch (cause) {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          if (interval) timer = setTimeout(() => void run(), interval);
        }
      }
    }
    void run();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [load, interval, version]);
  return { data, error, loading, refresh };
}

const stateLabels: Record<string, string> = {
  active: '已授权', blocked: '未放行', expired: '已过期', revoked: '已撤销',
  queued: '排队中', running: '运行中', succeeded: '成功', failed: '失败',
  timed_out: '已超时', cancelled: '已取消', interrupted: '已中断',
};
const permissionLabels: Record<Permission, string> = {
  read: '读取与监控', exec: '执行命令', 'files:write': '写入文件', deploy: '应用发布',
};
const permissions: Permission[] = ['read', 'exec', 'files:write', 'deploy'];
const activeJob = (job: Job) => job.status === 'running' || job.status === 'queued';
function Badge({ state }: { state: string }) {
  return <span className={`badge badge-${state}`}><i />{stateLabels[state] ?? state}</span>;
}
function Notice({ children }: { children: ReactNode }) {
  return <div className="notice" role="alert">{children}</div>;
}
function Empty({ children }: { children: ReactNode }) {
  return <div className="empty"><span className="empty-icon">◎</span><p>{children}</p></div>;
}
function Modal({ title, children, close }: { title: string; children: ReactNode; close: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    return () => dialog?.close();
  }, []);
  return <dialog ref={ref} onCancel={(event) => { event.preventDefault(); close(); }} aria-label={title}>
    <div className="modal-header"><h2>{title}</h2><button className="icon-button" onClick={close} aria-label="关闭对话框">×</button></div>
    <div className="modal-body">{children}</div>
  </dialog>;
}

export default function App() {
  const [session, setSession] = useState<{ token: string; peer: string } | null>(null);
  const [loginMessage, setLoginMessage] = useState('');
  const call = useCallback<Call>(async (path, schema, init) => {
    if (!session) throw new Error('请先登录');
    try { return await request(session.token, path, schema, init); }
    catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setSession(null);
        setLoginMessage('管理员授权已失效，请重新登录。');
      }
      throw error;
    }
  }, [session]);
  if (!session) return <Login message={loginMessage} onLogin={(token, peer) => {
    setSession({ token, peer }); setLoginMessage('');
  }} />;
  return <ApiContext.Provider value={call}>
    <Portal peer={session.peer} logout={() => setSession(null)} />
  </ApiContext.Provider>;
}

function Login({ message, onLogin }: { message: string; onLogin: (token: string, peer: string) => void }) {
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setBusy(true); setError('');
    try {
      const session = await request(token.trim(), '/session', sessionSchema, { method: 'POST' });
      onLogin(token.trim(), session.peer_ip);
      setToken('');
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  return <main className="login-layout">
    <section className="login-story">
      <div className="brand"><span className="brand-mark">L</span> LAN<span className="brand-light">/ AGENT</span></div>
      <div><p className="eyebrow">YOUR INFRASTRUCTURE. YOUR CONTROL.</p>
        <h1>管理每一次接入，<br />看清每一个任务。</h1>
        <p className="story-text">为内网 Agent 提供清晰、可追溯的运维入口。<br />授权、任务与审计，在同一个控制台完成。</p>
        <div className="story-tags"><span>HTTPS</span><span>MCP</span><span>USER-SCOPED</span></div>
      </div>
      <p className="story-footer">LAN Operations Agent <span>Management Portal / 0.3</span></p>
    </section>
    <section className="login-panel"><form onSubmit={(event) => void submit(event)}>
      <span className="section-number">01 / ADMIN ACCESS</span>
      <h2>登录管理控制台</h2><p className="muted">使用独立管理员 Token，不接受 Agent 接入 Token。</p>
      {(error || message) && <Notice>{error || message}</Notice>}
      <label>管理员 Token<input type="password" autoComplete="off" required value={token}
        onChange={(event) => setToken(event.target.value)} placeholder="输入 admin-token 文件中的凭据" /></label>
      <button className="primary full" disabled={busy || !token.trim()}>{busy ? '验证中…' : '进入控制台 →'}</button>
      <div className="login-hint"><strong>仅保存在当前页面内存中</strong><p>凭据不会写入浏览器存储。刷新页面或退出登录后需重新输入。</p></div>
      <p className="tiny muted">首次使用？请先在服务器创建独立的 admin-token 文件，并配置 HTTPS。</p>
    </form></section>
  </main>;
}

type Page = 'monitoring' | 'tokens' | 'jobs' | 'audit';
const pages: Record<Page, { title: string; subtitle: string; icon: string }> = {
  monitoring: { title: '资源监控', subtitle: '集中查看 Agent 所在系统的资源状态，按需选择采集内容。', icon: '◉' },
  tokens: { title: '接入授权', subtitle: '为每个客户端分配独立凭据，明确它可以从哪里接入、执行什么。', icon: '◇' },
  jobs: { title: '任务监控', subtitle: '跟踪任务状态、查看输出，并在必要时停止执行。', icon: '▤' },
  audit: { title: '审计日志', subtitle: '沿着操作记录回溯授权变更、客户端请求与任务执行。', icon: '◷' },
};

function Portal({ peer, logout }: { peer: string; logout: () => void }) {
  const api = useApi();
  const [page, setPage] = useState<Page>('tokens');
  const status = useResource(useCallback((signal) => api('/status', statusSchema, { signal }), [api]), 10000);
  const tokens = useResource(useCallback((signal) => api('/tokens', tokensSchema, { signal }), [api]), 15000);
  const jobs = useResource(useCallback((signal) => api('/jobs', jobsSchema, { signal }), [api]), 3000);
  const allowed = tokens.data?.filter((token) => tokenState(token) === 'active').length;
  const running = jobs.data?.filter(activeJob).length;
  const failed = jobs.data?.filter((job) => ['failed', 'timed_out', 'interrupted'].includes(job.status)).length;
  return <div className="app-shell">
    <aside className="sidebar">
      <div className="brand"><span className="brand-mark">L</span>LAN<span className="brand-light">/ AGENT</span></div>
      <span className="nav-caption">MANAGEMENT</span>
      <nav>{(Object.keys(pages) as Page[]).map((key) => <button key={key} className={page === key ? 'nav-item selected' : 'nav-item'}
        aria-current={page === key ? 'page' : undefined} onClick={() => setPage(key)}>
        <span className="nav-icon">{pages[key].icon}</span>{pages[key].title}
        {key === 'jobs' && running !== undefined && running > 0 && <span className="nav-count">{running}</span>}
      </button>)}</nav>
      <div className="sidebar-bottom"><div className="guard-symbol">⌁</div><strong>最小权限，明确边界</strong>
        <p>空 IP 白名单默认拒绝接入。<br />Token 权限不替代操作系统隔离。</p>
        <span className="version">AGENT PORTAL · V0.3</span>
      </div>
    </aside>
    <div className="main-area">
      <header className="topbar"><div className="breadcrumb">控制台 <span>/</span> <strong>{pages[page].title}</strong></div>
        <div className="topbar-actions"><span className={`connection ${status.error ? 'offline' : ''}`}>
          <i />{status.error ? '连接异常' : status.data ? 'Agent 在线' : '连接中'}</span>
          <span className="admin-avatar">A</span><span className="admin-label">管理员</span>
          <button className="text-button" onClick={logout}>退出</button>
        </div>
      </header>
      <main className="content">
        <div className="page-heading"><div><p className="eyebrow">OPERATIONS / {page.toUpperCase()}</p>
          <h1>{pages[page].title}</h1><p className="muted">{pages[page].subtitle}</p></div>
          <div className="host-label"><span>当前管理连接</span><code>{peer}</code></div>
        </div>
        {status.error && <Notice>{status.error} · 页面数据可能已过期</Notice>}
        {page !== 'monitoring' && <section className="metrics" aria-label="Agent 概览">
          <Metric label="已授权 Token" value={tokens.error ? '—' : allowed} note={tokens.error ? '获取失败' : `${tokens.data?.length ?? '—'} 个接入凭据`} />
          <Metric label="正在执行" value={jobs.error ? '—' : running} note="每 3 秒刷新任务状态" />
          <Metric label="异常任务" value={jobs.error ? '—' : failed} note="最近保留的任务记录" warning={Boolean(failed)} />
          <Metric label="可用磁盘" value={status.data ? `${(status.data.disk_free_bytes / 1024 ** 3).toFixed(1)} GB` : undefined}
            note={status.data ? `UID ${status.data.uid} · 用户级 Agent` : '等待服务器响应'} />
        </section>}
        {page === 'monitoring' && <Monitoring api={api} />}
        {page === 'tokens' && <TokensPanel data={tokens.data} error={tokens.error} refresh={tokens.refresh} peer={peer} status={status.data} />}
        {page === 'jobs' && <JobsPanel data={jobs.data} error={jobs.error} refresh={jobs.refresh} />}
        {page === 'audit' && <AuditPanel />}
        <footer className="page-footer"><span>所有接入均受独立 Token 与来源 IP 约束</span><span>HTTPS API + MCP / LAN Operations</span></footer>
      </main>
    </div>
  </div>;
}

function Metric({ label, value, note, warning }: { label: string; value?: string | number; note: string; warning?: boolean }) {
  return <article className={`metric ${warning ? 'metric-warning' : ''}`}>
    <span>{label}</span><strong>{value ?? '—'}</strong><small>{note}</small>
  </article>;
}

function TokensPanel({ data, error, refresh, peer, status }: {
  data?: AccessToken[]; error: string; refresh: () => void; peer: string; status?: AgentStatus;
}) {
  const api = useApi();
  const [search, setSearch] = useState('');
  const [editing, setEditing] = useState<AccessToken | 'new' | null>(null);
  const [revoking, setRevoking] = useState<AccessToken | null>(null);
  const [secret, setSecret] = useState('');
  const [actionError, setActionError] = useState('');
  const [busy, setBusy] = useState(false);
  const [copied, setCopied] = useState(false);
  const filtered = data?.filter((token) => `${token.name} ${token.id}`.toLowerCase().includes(search.toLowerCase()));
  async function revoke() {
    if (!revoking) return;
    setBusy(true); setActionError('');
    try {
      await api(`/tokens/${revoking.id}/revoke`, updatedSchema, { method: 'POST' });
      setRevoking(null); refresh();
    } catch (cause) { setActionError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  return <>
    <section className="panel">
      <div className="panel-heading"><div><h2>客户端凭据 <span className="count">{data?.length ?? '—'}</span></h2>
        <p>独立授权 · 即时撤销 · 来源限制</p></div>
        <button className="primary" onClick={() => setEditing('new')}>＋ 创建 Token</button>
      </div>
      <div className="toolbar"><input className="search" aria-label="搜索 Token" placeholder="搜索名称或 Token ID…" value={search}
        onChange={(event) => setSearch(event.target.value)} /><button className="secondary" onClick={refresh}>刷新</button></div>
      {error && <Notice>{error}</Notice>}
      <div className="table-scroll"><table><thead><tr><th>客户端 / TOKEN</th><th>状态</th><th>IP 白名单</th><th>权限</th><th>最近接入 / 到期</th><th>操作</th></tr></thead>
        <tbody>{filtered?.map((token) => <tr key={token.id}>
          <td><strong className="cell-title">{token.name}</strong><code className="subline">{token.prefix}•••• <span title={token.id}>/ {token.id.slice(0, 8)}</span></code></td>
          <td><Badge state={tokenState(token)} /></td>
          <td><div className="tag-stack">{token.allowed_cidrs.length ? token.allowed_cidrs.map((cidr) => <code className="tag" key={cidr}>{cidr}</code>) : <span className="amber-text">未配置，拒绝接入</span>}</div></td>
          <td><div className="tag-stack">{token.permissions.map((permission) => <span className="tag permission" key={permission}>{permissionLabels[permission]}</span>)}
            {!token.permissions.length && <span className="muted">无操作权限</span>}</div></td>
          <td className="date-cell">{formatTime(token.last_used_at)}<span className="subline">到期：{token.expires_at ? formatTime(token.expires_at) : '永不过期'}</span></td>
          <td><div className="row-actions"><button className="text-button" disabled={token.revoked_at !== null} onClick={() => setEditing(token)}>编辑</button>
            <button className="text-button danger-text" disabled={token.revoked_at !== null} onClick={() => { setRevoking(token); setActionError(''); }}>撤销</button></div></td>
        </tr>)}</tbody>
      </table></div>
      {!data && !error && <Empty>正在加载接入凭据…</Empty>}
      {filtered?.length === 0 && <Empty>没有匹配的接入凭据</Empty>}
      <div className="panel-footnote"><span className="info-dot">i</span>未配置 IP/CIDR 时拒绝接入。凭据仅在创建时完整展示一次。</div>
    </section>
    {editing && <TokenForm initial={editing === 'new' ? undefined : editing} peer={peer} status={status}
      close={() => setEditing(null)} saved={(value) => { setEditing(null); setSecret(value); setCopied(false); refresh(); }} />}
    {revoking && <Modal title="撤销接入授权" close={() => { if (!busy) setRevoking(null); }}>
      <p>确认撤销 <strong>{revoking.name}</strong>？此操作不可恢复，后续 API 和 MCP 请求将被拒绝。</p>
      <p className="muted">已经启动的任务不会自动取消，可在任务监控中单独停止。</p>
      {actionError && <Notice>{actionError}</Notice>}
      <div className="form-actions"><button className="secondary" disabled={busy} onClick={() => setRevoking(null)}>保留授权</button>
        <button className="danger" disabled={busy} onClick={() => void revoke()}>{busy ? '撤销中…' : '确认撤销'}</button></div>
    </Modal>}
    {secret && <Modal title="Token 已创建" close={() => { setSecret(''); setActionError(''); }}>
      <div className="success-note">请立即安全保存。关闭后无法再次查看完整 Token。</div>
      <label>新接入 Token<textarea className="secret" readOnly value={secret} rows={3} /></label>
      {actionError && <Notice>{actionError}</Notice>}
      <div className="form-actions"><button className="secondary" onClick={() => {
        if (!navigator.clipboard) { setActionError('浏览器不支持剪贴板，请手动选择并复制 Token。'); return; }
        void navigator.clipboard.writeText(secret).then(() => setCopied(true)).catch(() => setActionError('复制失败，请手动选择并复制 Token。'));
      }}>{copied ? '已复制' : '复制 Token'}</button><button className="primary" onClick={() => { setSecret(''); setActionError(''); }}>已安全保存</button></div>
    </Modal>}
  </>;
}

function TokenForm({ initial, peer, status, close, saved }: {
  initial?: AccessToken; peer: string; status?: AgentStatus; close: () => void; saved: (secret: string) => void;
}) {
  const api = useApi();
  const [name, setName] = useState(initial?.name ?? '');
  const [cidrs, setCidrs] = useState(initial?.allowed_cidrs.join('\n') ?? '');
  const [selected, setSelected] = useState<Permission[]>(initial?.permissions ?? ['read']);
  const [expiry, setExpiry] = useState(() => {
    if (!initial?.expires_at) return '';
    const date = new Date(initial.expires_at * 1000);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const globallyEnabled: Record<Permission, boolean> = {
    read: true, exec: status?.exec_enabled ?? false,
    'files:write': status?.files_write_enabled ?? false, deploy: status?.deploy_enabled ?? false,
  };
  async function submit(event: FormEvent) {
    event.preventDefault(); setError('');
    const expiresAt = expiry ? new Date(expiry).getTime() / 1000 : null;
    if (expiresAt !== null && (!Number.isFinite(expiresAt) || expiresAt <= Date.now() / 1000)) {
      setError('到期时间必须晚于当前时间。'); return;
    }
    const policy: TokenPolicy = {
      name: name.trim(), allowed_cidrs: cidrs.split(/[\s,]+/).filter(Boolean),
      permissions: selected, expires_at: expiresAt,
    };
    setBusy(true);
    try {
      if (initial) {
        await api(`/tokens/${initial.id}`, updatedSchema, { method: 'PUT', body: JSON.stringify(policy) });
        saved('');
      } else {
        const result = await api('/tokens', createdTokenSchema, { method: 'POST', body: JSON.stringify(policy) });
        saved(result.token);
      }
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  return <Modal title={initial ? '编辑接入授权' : '创建接入 Token'} close={() => { if (!busy) close(); }}>
    <form onSubmit={(event) => void submit(event)}>
      {error && <Notice>{error}</Notice>}
      <label>客户端名称<input required maxLength={80} value={name} onChange={(event) => setName(event.target.value)} placeholder="例如：Codex · 开发工作站" /></label>
      <label>允许的 IP / CIDR<textarea rows={3} value={cidrs} onChange={(event) => setCidrs(event.target.value)}
        placeholder={'192.168.1.20\n10.20.0.0/24\n2001:db8::/64'} /></label>
      <div className="field-note"><span>每行一个，支持 IPv4 / IPv6；留空将拒绝所有接入。</span>
        <button type="button" className="text-button" onClick={() => setCidrs(peer)}>使用当前 IP</button></div>
      <fieldset><legend>允许的操作</legend><div className="permission-grid">{permissions.map((permission) => <label className="checkbox-card" key={permission}>
        <input type="checkbox" checked={selected.includes(permission)} onChange={(event) => setSelected(
          event.target.checked ? [...selected, permission] : selected.filter((value) => value !== permission),
        )} /><span>{permissionLabels[permission]}<small>{globallyEnabled[permission] ? permission : 'Agent 全局开关未开启'}</small></span>
      </label>)}</div></fieldset>
      <label>到期时间 <span className="muted">(可选)</span><input type="datetime-local" value={expiry} onChange={(event) => setExpiry(event.target.value)} /></label>
      {selected.some((permission) => permission !== 'read') && <div className="warning-note">命令执行、文件写入和发布可能获得 Agent 用户权限下的代码执行能力。请仅授权可信客户端。</div>}
      <div className="form-actions"><button type="button" className="secondary" disabled={busy} onClick={close}>取消</button>
        <button className="primary" disabled={busy || !name.trim()}>{busy ? '保存中…' : initial ? '保存授权' : '创建凭据'}</button></div>
    </form>
  </Modal>;
}

function JobsPanel({ data, error, refresh }: { data?: Job[]; error: string; refresh: () => void }) {
  const [filter, setFilter] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState<string | null>(null);
  const filtered = useMemo(() => data?.filter((job) =>
    (!filter || job.status === filter) && `${job.id} ${job.actor ?? ''}`.includes(search),
  ), [data, filter, search]);
  return <section className="panel">
    <div className="panel-heading"><div><h2>执行记录 <span className="count">{data?.length ?? '—'}</span></h2><p>最多展示最近 200 条任务 · 自动轮询</p></div>
      <button className="secondary" onClick={refresh}>立即刷新</button></div>
    <div className="toolbar"><input className="search" aria-label="搜索任务" placeholder="搜索任务或接入 Token ID…" value={search} onChange={(event) => setSearch(event.target.value)} />
      <select aria-label="任务状态筛选" value={filter} onChange={(event) => setFilter(event.target.value)}>
        <option value="">全部状态</option>{['queued', 'running', 'succeeded', 'failed', 'timed_out', 'cancelled', 'interrupted'].map((value) => <option key={value} value={value}>{stateLabels[value]}</option>)}
      </select></div>
    {error && <Notice>{error} · 任务数据可能已过期</Notice>}
    <div className="table-scroll"><table><thead><tr><th>任务 ID</th><th>状态</th><th>接入来源</th><th>提交时间</th><th>退出码</th><th>操作</th></tr></thead>
      <tbody>{filtered?.map((job) => <tr key={job.id}>
        <td><code title={job.id}>{job.id.slice(0, 12)}</code>{Boolean(job.truncated) && <span className="subline amber-text">输出已截断</span>}</td>
        <td><Badge state={job.status} /></td><td><code>{job.actor ?? '本地 / 历史任务'}</code><span className="subline">{job.peer_ip ?? '—'}</span></td>
        <td className="date-cell">{formatTime(job.created)}</td><td><code>{job.exit_code ?? '—'}</code></td>
        <td><button className="text-button" onClick={() => setSelected(job.id)}>查看输出 →</button></td>
      </tr>)}</tbody>
    </table></div>
    {!data && !error && <Empty>正在读取任务状态…</Empty>}
    {filtered?.length === 0 && <Empty>暂无匹配任务。通过 HTTP API 或 MCP 提交任务后将在此显示。</Empty>}
    <div className="panel-footnote"><span className="info-dot">i</span>取消仅提交停止请求，请以最终任务状态为准。</div>
    {selected && <JobModal id={selected} close={() => setSelected(null)} changed={refresh} />}
  </section>;
}

function JobModal({ id, close, changed }: { id: string; close: () => void; changed: () => void }) {
  const api = useApi();
  const job = useResource(useCallback((signal) => api(`/jobs/${id}`, jobDetailSchema, { signal }), [api, id]), 2000);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function cancel() {
    setBusy(true); setError('');
    try {
      await api(`/jobs/${id}/cancel`, jobDetailSchema, { method: 'POST' });
      setConfirming(false); job.refresh(); changed();
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  return <Modal title="任务详情" close={close}>
    {(job.error || error) && <Notice>{job.error || error}</Notice>}
    <div className="job-meta"><code>{id}</code>{job.data && <Badge state={job.data.status} />}</div>
    {job.data && <><p className="muted">退出码 {job.data.exit_code ?? '—'} · {formatTime(job.data.created)}</p>
      {job.data.error && <Notice>{job.data.error}</Notice>}
      {Boolean(job.data.truncated) && <div className="warning-note">仅保留前 1 MiB 输出，超出部分已截断。</div>}
      <div className="terminal-heading"><span>STDOUT + STDERR</span><span>每 2 秒刷新</span></div>
      <pre className="terminal" aria-label="任务输出">{job.data.output || '暂无输出'}</pre>
      {activeJob(job.data) && (confirming ? <div className="cancel-confirm"><span>将终止该任务的进程组，确认继续？</span>
        <button className="secondary" disabled={busy} onClick={() => setConfirming(false)}>返回</button>
        <button className="danger" disabled={busy} onClick={() => void cancel()}>{busy ? '提交中…' : '确认取消'}</button></div>
        : <div className="form-actions"><button className="danger" onClick={() => setConfirming(true)}>取消任务</button></div>)}
    </>}
    {!job.data && !job.error && <Empty>正在加载任务输出…</Empty>}
  </Modal>;
}

function AuditPanel() {
  const api = useApi();
  const [draft, setDraft] = useState({ event: '', actor: '', peer_ip: '' });
  const [filter, setFilter] = useState(draft);
  const [cursors, setCursors] = useState<(number | undefined)[]>([undefined]);
  const before = cursors.at(-1);
  const load = useCallback((signal: AbortSignal) => {
    const query = new URLSearchParams({ ...filter, limit: '30' });
    if (before !== undefined) query.set('before', String(before));
    return api(`/audit?${query}`, auditPageSchema, { signal });
  }, [api, filter, before]);
  const audit = useResource<AuditPage>(load);
  function apply(event: FormEvent) {
    event.preventDefault(); setFilter({ ...draft }); setCursors([undefined]);
  }
  return <section className="panel">
    <div className="panel-heading"><div><h2>操作审计</h2><p>最近 10,000 条持久化事件 · 按事件 ID 倒序</p></div>
      <button className="secondary" onClick={() => { setCursors([undefined]); audit.refresh(); }}>刷新最新</button></div>
    <form className="toolbar audit-filters" onSubmit={apply}>
      <input aria-label="审计事件筛选" placeholder="事件，例如 job_finished" value={draft.event} onChange={(event) => setDraft({ ...draft, event: event.target.value })} />
      <input aria-label="审计操作者筛选" placeholder="操作者：admin / Token ID" value={draft.actor} onChange={(event) => setDraft({ ...draft, actor: event.target.value })} />
      <input aria-label="审计 IP 筛选" placeholder="来源 IP（精确匹配）" value={draft.peer_ip} onChange={(event) => setDraft({ ...draft, peer_ip: event.target.value })} />
      <button className="secondary">筛选</button>
    </form>
    {audit.error && <Notice>{audit.error}</Notice>}
    <div className="table-scroll"><table><thead><tr><th>时间 / 事件 ID</th><th>事件</th><th>操作者</th><th>来源 IP</th><th>详情</th></tr></thead>
      <tbody>{audit.data?.items.map((event) => <tr key={event.id}>
        <td className="date-cell">{formatTime(event.time)}<span className="subline">#{event.id}</span></td>
        <td><span className={`event-tag ${/denied|rejected|failed/.test(event.event) ? 'event-warning' : ''}`}>{event.event}</span></td>
        <td><code>{event.actor ?? 'system'}</code></td><td><code>{event.peer_ip ?? '—'}</code></td>
        <td><details><summary>查看详情</summary><pre className="audit-detail">{JSON.stringify({
          request_id: event.request_id, ...event.details,
        }, null, 2)}</pre></details></td>
      </tr>)}</tbody>
    </table></div>
    {!audit.data && !audit.error && <Empty>正在查询审计记录…</Empty>}
    {audit.data?.items.length === 0 && <Empty>没有匹配的审计事件</Empty>}
    <div className="pagination"><span>第 {cursors.length} 页 · 每页 30 条</span><div>
      <button className="secondary" disabled={cursors.length === 1 || audit.loading} onClick={() => setCursors((value) => value.slice(0, -1))}>上一页</button>
      <button className="secondary" disabled={!audit.data?.next_cursor || audit.loading} onClick={() => {
        const next = audit.data?.next_cursor;
        if (next) setCursors((value) => [...value, next]);
      }}>下一页</button></div></div>
  </section>;
}
