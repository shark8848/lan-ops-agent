import { z } from 'zod';

export const permissionSchema = z.enum(['read', 'exec', 'files:write', 'deploy']);
export type Permission = z.infer<typeof permissionSchema>;
export const tokenSchema = z.object({
  id: z.string(), name: z.string(), prefix: z.string(),
  allowed_cidrs: z.array(z.string()), permissions: z.array(permissionSchema),
  created_at: z.number(), expires_at: z.number().nullable(),
  revoked_at: z.number().nullable(), last_used_at: z.number().nullable(),
});
export type AccessToken = z.infer<typeof tokenSchema>;
export type TokenPolicy = Pick<AccessToken, 'name' | 'allowed_cidrs' | 'permissions' | 'expires_at'>;
export const tokensSchema = z.array(tokenSchema);
export const createdTokenSchema = z.object({ id: z.string(), token: z.string() });
export const updatedSchema = z.object({ id: z.string() });
export const sessionSchema = z.object({ role: z.literal('admin'), peer_ip: z.string() });
export const statusSchema = z.object({
  uid: z.number(), load_average: z.array(z.number()), disk_free_bytes: z.number(),
  workspace: z.string(), exec_enabled: z.boolean(), files_write_enabled: z.boolean(),
  deploy_enabled: z.boolean(), active_jobs: z.number(),
});
export type AgentStatus = z.infer<typeof statusSchema>;
export const jobStateSchema = z.enum([
  'queued', 'running', 'succeeded', 'failed', 'timed_out', 'cancelled', 'interrupted',
]);
export const jobSchema = z.object({
  id: z.string(), created: z.number(), status: jobStateSchema,
  exit_code: z.number().nullable(), truncated: z.union([z.boolean(), z.number()]),
  error: z.string().nullable(), actor: z.string().nullable(), peer_ip: z.string().nullable(),
});
export const jobsSchema = z.array(jobSchema);
export const jobDetailSchema = jobSchema.extend({ output: z.string() });
export type Job = z.infer<typeof jobSchema>;
export type JobDetail = z.infer<typeof jobDetailSchema>;
export const auditSchema = z.object({
  id: z.number(), time: z.number(), event: z.string(), actor: z.string().nullable(),
  peer_ip: z.string().nullable(), request_id: z.string().nullable(),
  details: z.record(z.string(), z.unknown()),
});
export const auditPageSchema = z.object({
  items: z.array(auditSchema), next_cursor: z.number().nullable(),
});
export type AuditPage = z.infer<typeof auditPageSchema>;

export class ApiError extends Error {
  constructor(message: string, public status: number) { super(message); }
}

export async function request<T>(
  token: string, path: string, schema: z.ZodType<T>, init: RequestInit = {},
): Promise<T> {
  const response = await fetch(`/api/admin${path}`, {
    ...init,
    credentials: 'omit',
    cache: 'no-store',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
  });
  const payload: unknown = await response.json();
  if (!response.ok) {
    const error = z.object({ error: z.string() }).safeParse(payload);
    throw new ApiError(error.success ? error.data.error : `请求失败 (${response.status})`, response.status);
  }
  return schema.parse(payload);
}

export function errorMessage(error: unknown): string {
  if (error instanceof z.ZodError) return '服务器返回的数据格式不兼容，请检查 Agent 版本。';
  if (error instanceof Error) return error.message;
  return '请求失败，请检查网络和服务状态。';
}

export function formatTime(value: number | null): string {
  return value === null ? '—' : new Date(value * 1000).toLocaleString('zh-CN', { hour12: false });
}

export function tokenState(token: AccessToken): 'active' | 'blocked' | 'expired' | 'revoked' {
  if (token.revoked_at !== null) return 'revoked';
  if (token.expires_at !== null && token.expires_at <= Date.now() / 1000) return 'expired';
  if (!token.allowed_cidrs.length || !token.permissions.length) return 'blocked';
  return 'active';
}
