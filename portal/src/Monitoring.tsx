import { useEffect, useState } from 'react';
import type { FormEvent, ReactNode } from 'react';
import { z } from 'zod';
import { errorMessage, formatTime } from './api';

export const metricNames = ['cpu', 'memory', 'disks', 'network', 'docker'] as const;
type MetricName = typeof metricNames[number];
const labels: Record<MetricName, string> = { cpu: 'CPU', memory: '内存', disks: '磁盘', network: '网络', docker: 'Docker' };
const configSchema = z.object({
  enabled: z.array(z.enum(metricNames)), interval_seconds: z.number(),
  disk_paths: z.array(z.string()), interfaces: z.array(z.string()),
});
type Config = z.infer<typeof configSchema>;
const nullableNumber = z.number().nullable();
function block<T extends z.ZodType>(data: T) {
  return z.object({ status: z.enum(['ok', 'disabled', 'error']), data: data.nullable(), error: z.string().nullable() });
}
const snapshotSchema = z.object({
  config: configSchema, stale: z.boolean(), collector_error: z.string().nullable(),
  history: z.array(z.object({ time: z.number(), cpu: nullableNumber, memory: nullableNumber })),
  sample: z.object({
    started_at: z.number(), finished_at: z.number(),
    cpu: block(z.object({ percent: nullableNumber, logical_cpus: nullableNumber, load_average: z.array(z.number()) })),
    memory: block(z.object({
      total: z.number(), available: z.number(), used: z.number(), percent: z.number(),
      swap_total: z.number(), swap_used: z.number(), swap_percent: z.number(),
    })),
    disks: block(z.object({ items: z.array(z.object({
      path: z.string(), total: nullableNumber, used: nullableNumber, free: nullableNumber,
      percent: nullableNumber, error: z.string().nullable(),
    })) })),
    network: block(z.object({ items: z.array(z.object({
      name: z.string(), rx_bytes: nullableNumber, tx_bytes: nullableNumber,
      rx_per_second: nullableNumber, tx_per_second: nullableNumber,
      is_up: z.boolean().nullable(), errors: nullableNumber, drops: nullableNumber, error: z.string().nullable(),
    })) })),
    docker: block(z.object({
      version: z.string(), total: z.number(), running: z.number(), limited: z.boolean(),
      items: z.array(z.object({
        id: z.string(), name: z.string(), image: z.string(), state: z.string(), status: z.string(),
        cpu_percent: nullableNumber, memory_used: nullableNumber, memory_limit: nullableNumber,
        error: z.string().nullable(),
      })),
    })),
  }).nullable(),
});
type Snapshot = z.infer<typeof snapshotSchema>;
type Call = <T>(path: string, schema: z.ZodType<T>, init?: RequestInit) => Promise<T>;
const percent = (value: number | null | undefined) => value == null ? '—' : `${value.toFixed(1)}%`;
function bytes(value: number | null | undefined): string {
  if (value == null) return '—';
  const units = ['B', 'KiB', 'MiB', 'GiB', 'TiB'];
  const index = Math.min(4, Math.floor(Math.log(Math.max(1, value)) / Math.log(1024)));
  return `${(value / 1024 ** index).toFixed(index ? 1 : 0)} ${units[index]}`;
}
function rate(value: number | null | undefined): string {
  return value == null ? '等待采样' : `${bytes(value)}/s`;
}

function Trend({ points, label }: { points: (number | null)[]; label: string }) {
  const segments: string[] = [];
  let segment: string[] = [];
  points.forEach((point, index) => {
    if (point === null) { if (segment.length) segments.push(segment.join(' ')); segment = []; }
    else segment.push(`${index / Math.max(1, points.length - 1) * 400},${64 - Math.max(0, Math.min(100, point)) * .6}`);
  });
  if (segment.length) segments.push(segment.join(' '));
  return <svg className="monitor-trend" viewBox="0 0 400 70" role="img" aria-label={label}>
    <path d="M0 64 H400 M0 34 H400 M0 4 H400" className="trend-grid" />
    {segments.map((value, index) => <polyline key={index} points={value} />)}
  </svg>;
}

function Card({ title, status, children, wide = false }: {
  title: string; status?: { status: string; error: string | null }; children: ReactNode; wide?: boolean;
}) {
  return <section className={`panel monitor-card ${wide ? 'monitor-wide' : ''}`} aria-label={`${title}监控`}>
    <div className="panel-heading"><h2>{title}</h2>
      <span className={`badge ${status?.status === 'error' ? 'badge-failed' : 'badge-active'}`}>
        {status?.status === 'error' ? '采集异常' : status ? '采集中' : '等待采样'}</span>
    </div>
    {status?.error ? <div className="notice" role="alert">{status.error}</div> : children}
  </section>;
}

export default function Monitoring({ api }: { api: Call }) {
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [error, setError] = useState('');
  const [editing, setEditing] = useState(false);
  const [refresh, setRefresh] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const result = await api('/monitoring', snapshotSchema, { signal: controller.signal });
        if (!controller.signal.aborted) { setSnapshot(result); setError(''); }
      } catch (cause) {
        if (!controller.signal.aborted) setError(errorMessage(cause));
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(() => void poll(), 2000);
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, refresh]);
  const sample = snapshot?.sample;
  const cpu = sample?.cpu.data;
  const memory = sample?.memory.data;
  const enabled = snapshot?.config.enabled ?? [];
  return <>
    <div className="panel monitor-toolbar">
      <div><strong>Agent 所在 Linux 系统</strong><p className="muted">
        {snapshot ? `采集周期 ${snapshot.config.interval_seconds} 秒` : '正在读取监控配置'}
        {' · '}最近采样 {formatTime(sample?.finished_at ?? null)}
      </p></div>
      <div className="row-actions"><button className="secondary" onClick={() => setRefresh((value) => value + 1)}>刷新监控</button>
        <button className="primary" disabled={!snapshot} onClick={() => setEditing(true)}>配置采集项</button></div>
    </div>
    {(error || snapshot?.collector_error || snapshot?.stale) && <div className="notice" role="alert">{error || snapshot?.collector_error || '采样已过期，请检查 Agent 日志。'} 旧数据不能代表当前状态。</div>}
    <p className="monitor-scope muted">虚拟机内只能看到该虚拟机资源；容器内指标受命名空间影响，不代表物理宿主机或容器配额。CPU 与网络速率首次采样显示等待，第二次开始计算。</p>
    {snapshot && !enabled.length && <div className="panel empty">全部监控已关闭。点击“配置采集项”重新启用。</div>}
    <div className="monitor-grid">
      {enabled.includes('cpu') && <Card title="CPU" status={sample?.cpu}>
        <div className="monitor-value">{percent(cpu?.percent)}<span>总 CPU 使用率</span></div>
        <div className="monitor-facts"><span>{cpu?.logical_cpus ?? '—'} 个逻辑 CPU</span>
          <span>负载 1 / 5 / 15 分钟：{cpu?.load_average.map((value) => value.toFixed(2)).join(' / ') ?? '—'}</span></div>
        <Trend points={snapshot?.history.map((point) => point.cpu) ?? []} label="CPU 最近 60 次采样趋势" />
      </Card>}
      {enabled.includes('memory') && <Card title="内存" status={sample?.memory}>
        <div className="monitor-value">{percent(memory?.percent)}<span>{bytes(memory?.used)} / {bytes(memory?.total)}</span></div>
        <div className="monitor-facts"><span>可用 {bytes(memory?.available)}</span>
          <span>Swap {bytes(memory?.swap_used)} / {bytes(memory?.swap_total)}</span></div>
        <Trend points={snapshot?.history.map((point) => point.memory) ?? []} label="内存最近 60 次采样趋势" />
      </Card>}
      {enabled.includes('disks') && <Card title="磁盘" status={sample?.disks} wide>
        <div className="table-scroll"><table><thead><tr><th>监控路径</th><th>使用率</th><th>已用 / 总量</th><th>可用</th></tr></thead>
          <tbody>{sample?.disks.data?.items.map((disk) => <tr key={disk.path}><td><code>{disk.path}</code></td>
            <td>{disk.error ? <span className="danger-text">{disk.error}</span> : <><progress max={100} value={disk.percent ?? 0} aria-label={`${disk.path} 使用率`} /> {percent(disk.percent)}</>}</td>
            <td>{bytes(disk.used)} / {bytes(disk.total)}</td><td>{bytes(disk.free)}</td></tr>)}</tbody></table></div>
        {sample?.disks.data?.items.length === 0 && <p className="empty">未选择磁盘路径</p>}
        <div className="panel-footnote">显示路径所在文件系统容量；同一文件系统的多个路径可能显示相同容量。</div>
      </Card>}
      {enabled.includes('network') && <Card title="网络" status={sample?.network} wide>
        <div className="table-scroll"><table><thead><tr><th>网卡</th><th>状态</th><th>接收速率</th><th>发送速率</th><th>累计接收 / 发送</th><th>错误 / 丢包</th></tr></thead>
          <tbody>{sample?.network.data?.items.map((network) => <tr key={network.name}>
            <td><code>{network.name}</code></td><td>{network.error ? <span className="danger-text">{network.error}</span> : network.is_up === null ? '未知' : network.is_up ? 'UP' : 'DOWN'}</td>
            <td>{rate(network.rx_per_second)}</td><td>{rate(network.tx_per_second)}</td>
            <td>{bytes(network.rx_bytes)} / {bytes(network.tx_bytes)}</td><td>{network.errors ?? '—'} / {network.drops ?? '—'}</td>
          </tr>)}</tbody></table></div>
        {sample?.network.data?.items.length === 0 && <p className="empty">未发现网卡</p>}
        <div className="panel-footnote">速率基于相邻采样的单调时钟差值；计数器重置或网卡重新出现时等待下一次采样。</div>
      </Card>}
      {enabled.includes('docker') && <Card title="Docker" status={sample?.docker} wide>
        {sample?.docker.data && <><div className="monitor-facts"><span>Engine {sample.docker.data.version}</span>
          <span>{sample.docker.data.running} 运行 / {sample.docker.data.total} 个容器</span>
          {sample.docker.data.limited && <span className="amber-text">最多显示 20 个容器，优先运行中的容器</span>}</div>
          <div className="table-scroll"><table><thead><tr><th>容器 / 镜像</th><th>状态</th><th>CPU</th><th>内存 / 限制</th><th>采集信息</th></tr></thead>
            <tbody>{sample.docker.data.items.map((container) => <tr key={container.id}>
              <td><strong className="cell-title">{container.name || container.id}</strong><code className="subline">{container.image}</code></td>
              <td>{container.state}<span className="subline">{container.status}</span></td><td>{percent(container.cpu_percent)}</td>
              <td>{bytes(container.memory_used)} / {bytes(container.memory_limit)}</td>
              <td>{container.error ? <span className="danger-text">{container.error}</span> : '—'}</td>
            </tr>)}</tbody></table></div>
          {!sample.docker.data.items.length && <p className="empty">Docker 可访问，暂无容器</p>}
        </>}
        <div className="panel-footnote">只读采集，不操作容器。Docker CPU 按单核 100% 计算，可大于 100%；停止容器不采集 CPU/内存。</div>
      </Card>}
    </div>
    <p className="monitor-scope muted">趋势最多保留最近 60 次采样，重启或修改配置后清空。页面刷新只读取缓存，不会额外触发采集。</p>
    {editing && snapshot && <ConfigForm initial={snapshot.config} api={api} close={() => setEditing(false)} saved={(config) => {
      setSnapshot({ config, sample: null, history: [], stale: false, collector_error: null }); setEditing(false); setRefresh((value) => value + 1);
    }} />}
  </>;
}

function ConfigForm({ initial, api, close, saved }: { initial: Config; api: Call; close: () => void; saved: (config: Config) => void }) {
  const [enabled, setEnabled] = useState(initial.enabled);
  const [interval, setInterval] = useState(initial.interval_seconds);
  const [paths, setPaths] = useState(initial.disk_paths.join('\n'));
  const [interfaces, setInterfaces] = useState(initial.interfaces.join('\n'));
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const dialog = document.getElementById('monitor-config');
    if (dialog instanceof HTMLDialogElement) dialog.showModal();
    return () => { if (dialog instanceof HTMLDialogElement) dialog.close(); };
  }, []);
  async function submit(event: FormEvent) {
    event.preventDefault(); setBusy(true); setError('');
    try {
      const config = await api('/monitoring/config', configSchema, { method: 'PUT', body: JSON.stringify({
        enabled, interval_seconds: interval,
        disk_paths: paths.split('\n').map((value) => value.trim()).filter(Boolean),
        interfaces: interfaces.split(/[\s,]+/).filter(Boolean),
      }) });
      saved(config);
    } catch (cause) { setError(errorMessage(cause)); }
    finally { setBusy(false); }
  }
  return <dialog id="monitor-config" aria-label="监控采集设置" onCancel={(event) => { event.preventDefault(); if (!busy) close(); }}>
    <div className="modal-header"><h2>监控采集设置</h2><button className="icon-button" disabled={busy} onClick={close} aria-label="关闭监控设置">×</button></div>
    <form className="modal-body" onSubmit={(event) => void submit(event)}>
      <p className="muted">管理员统一配置，持久化到服务器，对所有管理页面生效。关闭项目后停止相应采集，无需重启。</p>
      {error && <div className="notice" role="alert">{error}</div>}
      <fieldset><legend>选择采集内容</legend><div className="permission-grid">{metricNames.map((name) => <label className="checkbox-card" key={name}>
        <input type="checkbox" checked={enabled.includes(name)} onChange={(event) => setEnabled(event.target.checked ? [...enabled, name] : enabled.filter((value) => value !== name))} />
        <span>{labels[name]}</span></label>)}</div></fieldset>
      <label>采集周期（秒）<input type="number" min={2} max={60} required value={interval} onChange={(event) => setInterval(event.target.valueAsNumber)} /></label>
      <label>磁盘路径（每行一个绝对路径）<textarea rows={3} disabled={!enabled.includes('disks')} value={paths} onChange={(event) => setPaths(event.target.value)} /></label>
      <p className="field-note">只选本机磁盘路径，避免可能阻塞的 NFS 等远程挂载；留空不采集任何路径。</p>
      <label>网络接口（留空为全部）<textarea rows={2} disabled={!enabled.includes('network')} value={interfaces} onChange={(event) => setInterfaces(event.target.value)} placeholder="eth0 或 ens160，每行一个" /></label>
      {enabled.includes('docker') && <div className="warning-note">Docker 需要当前用户有本机 Unix socket 访问权限。加入 docker 组通常等价于 root 能力，本功能不会自动授权或提权。</div>}
      <div className="form-actions"><button className="secondary" type="button" disabled={busy} onClick={close}>取消</button><button className="primary" disabled={busy}>{busy ? '保存中…' : '保存监控配置'}</button></div>
    </form>
  </dialog>;
}
