import { expect, test } from '@playwright/test';
import type { Page } from '@playwright/test';
import type { AccessToken, JobDetail } from '../src/api';

const adminToken = 'browser-test-administrator-not-a-real-secret';
const issuedToken = 'lan_browser_fixture_not_a_real_access_token';

async function mockApi(page: Page) {
  const now = Date.now() / 1000;
  let tokens: AccessToken[] = [{
    id: 'bootstrap', name: 'Initial access token', prefix: 'initial_',
    allowed_cidrs: [], permissions: ['read'], created_at: now,
    expires_at: null, revoked_at: null, last_used_at: null,
  }];
  let job: JobDetail = {
    id: 'job-browser-001', created: now, status: 'running', exit_code: null,
    truncated: false, error: null, output: '<script>alert("untrusted")</script>\nBuilding...',
    actor: 'bootstrap', peer_ip: '192.168.1.10',
  };
  await page.route('**/api/admin/**', async (route) => {
    const request = route.request();
    if (request.headers().authorization !== `Bearer ${adminToken}`) {
      await route.fulfill({ status: 401, json: { error: 'Invalid administrator token' } });
      return;
    }
    const url = new URL(request.url());
    const path = url.pathname.replace('/api/admin', '');
    if (path === '/session') {
      await route.fulfill({ json: { role: 'admin', peer_ip: '192.168.1.10' } });
    } else if (path === '/status') {
      await route.fulfill({ json: {
        uid: 1000, load_average: [0.2, 0.3, 0.1], disk_free_bytes: 75 * 1024 ** 3,
        workspace: '/home/agent/workspace', exec_enabled: true,
        files_write_enabled: false, deploy_enabled: false, active_jobs: 1,
      } });
    } else if (path === '/tokens' && request.method() === 'POST') {
      tokens = [{ ...request.postDataJSON(), id: 'new-client', prefix: 'lan_test',
        created_at: now, revoked_at: null, last_used_at: null }, ...tokens];
      await route.fulfill({ json: { id: 'new-client', token: issuedToken } });
    } else if (path === '/tokens') {
      await route.fulfill({ json: tokens });
    } else if (path.endsWith('/revoke')) {
      const id = path.split('/')[2];
      tokens = tokens.map((token) => token.id === id ? { ...token, revoked_at: now } : token);
      await route.fulfill({ json: { id, revoked: true } });
    } else if (path.startsWith('/tokens/') && request.method() === 'PUT') {
      const id = path.split('/')[2];
      tokens = tokens.map((token) => token.id === id ? { ...token, ...request.postDataJSON() } : token);
      await route.fulfill({ json: { id, updated: true } });
    } else if (path === '/jobs') {
      await route.fulfill({ json: [job] });
    } else if (path.endsWith('/cancel')) {
      job = { ...job, status: 'cancelled', exit_code: -9 };
      await route.fulfill({ json: job });
    } else if (path.startsWith('/jobs/')) {
      await route.fulfill({ json: job });
    } else if (path === '/audit') {
      const before = url.searchParams.get('before');
      await route.fulfill({ json: {
        items: [{ id: before ? 10 : 20, time: now,
          event: url.searchParams.get('event') || 'token_created',
          actor: 'admin', peer_ip: '192.168.1.10', request_id: 'browser-request',
          details: { token_id: 'new-client', status: 200 },
        }],
        next_cursor: before ? null : 20,
      } });
    } else {
      await route.fulfill({ status: 404, json: { error: 'Unknown test endpoint' } });
    }
  });
}

async function login(page: Page) {
  await page.goto('/portal/');
  await page.getByLabel('管理员 Token', { exact: true }).fill(adminToken);
  await page.getByRole('button', { name: /进入控制台/ }).click();
  await expect(page.getByRole('heading', { name: '接入授权', exact: true })).toBeVisible();
}

test.beforeEach(async ({ page }) => { await mockApi(page); });

test('rejects invalid login and never persists administrator credentials', async ({ page }) => {
  await page.goto('/portal/');
  await page.getByLabel('管理员 Token', { exact: true }).fill('wrong');
  await page.getByRole('button', { name: /进入控制台/ }).click();
  await expect(page.getByRole('alert')).toContainText('Invalid administrator token');
  await page.getByLabel('管理员 Token', { exact: true }).fill(adminToken);
  await page.getByRole('button', { name: /进入控制台/ }).click();
  await expect(page.getByRole('heading', { name: '接入授权', exact: true })).toBeVisible();
  const storage = await page.evaluate(() => ({ local: { ...localStorage }, session: { ...sessionStorage } }));
  expect(JSON.stringify(storage)).not.toContain(adminToken);
  await page.reload();
  await expect(page.getByRole('heading', { name: '登录管理控制台' })).toBeVisible();
});

test('creates a token once, edits its IP policy, and confirms revocation', async ({ page }) => {
  await login(page);
  await page.getByRole('button', { name: /创建 Token/ }).click();
  const dialog = page.getByRole('dialog', { name: '创建接入 Token' });
  await dialog.getByLabel('客户端名称').fill('Codex workstation');
  await dialog.getByRole('button', { name: '使用当前 IP' }).click();
  await expect(dialog.getByLabel('允许的 IP / CIDR')).toHaveValue('192.168.1.10');
  await dialog.getByRole('button', { name: '创建凭据' }).click();
  await expect(page.getByLabel('新接入 Token')).toHaveValue(issuedToken);
  await page.getByRole('button', { name: '已安全保存' }).click();
  const row = page.getByRole('row').filter({ hasText: 'Codex workstation' });
  await expect(row).toContainText('已授权');
  await expect(page.getByText(issuedToken, { exact: true })).toHaveCount(0);
  await row.getByRole('button', { name: '编辑' }).click();
  await page.getByLabel('允许的 IP / CIDR').fill('');
  await page.getByRole('button', { name: '保存授权' }).click();
  await expect(row).toContainText('未放行');
  await row.getByRole('button', { name: '撤销', exact: true }).click();
  await page.getByRole('button', { name: '确认撤销' }).click();
  await expect(row).toContainText('已撤销');
  await expect(row.getByRole('button', { name: '编辑' })).toBeDisabled();
});

test('filters jobs, renders output as text and cancels with confirmation', async ({ page }) => {
  let unexpectedDialog = false;
  page.on('dialog', async (dialog) => { unexpectedDialog = true; await dialog.dismiss(); });
  await login(page);
  await page.getByRole('button', { name: /任务监控/ }).click();
  await page.getByLabel('任务状态筛选').selectOption('failed');
  await expect(page.getByText(/暂无匹配任务/)).toBeVisible();
  await page.getByLabel('任务状态筛选').selectOption('running');
  await page.getByRole('button', { name: /查看输出/ }).click();
  await expect(page.getByLabel('任务输出')).toContainText('<script>alert("untrusted")</script>');
  expect(unexpectedDialog).toBe(false);
  await page.getByRole('button', { name: '取消任务', exact: true }).click();
  await page.getByRole('button', { name: '确认取消' }).click();
  await expect(page.getByRole('dialog')).toContainText('已取消');
});

test('filters and pages audit records', async ({ page }) => {
  await login(page);
  await page.getByRole('button', { name: /审计日志/ }).click();
  await expect(page.getByText('#20', { exact: true })).toBeVisible();
  await page.getByRole('button', { name: '下一页' }).click();
  await expect(page.getByText('#10', { exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: '下一页' })).toBeDisabled();
  await page.getByLabel('审计事件筛选').fill('job_finished');
  await page.getByRole('button', { name: '筛选', exact: true }).click();
  await expect(page.getByText('job_finished', { exact: true })).toBeVisible();
  await page.getByText('查看详情', { exact: true }).click();
  await expect(page.getByText(/"request_id": "browser-request"/)).toBeVisible();
  await expect(page.getByText('#20', { exact: true })).toBeVisible();
});

test('shows API failures and clears an expired administrator session', async ({ page }) => {
  await login(page);
  await page.route('**/api/admin/tokens', (route) => route.fulfill({ status: 503, json: { error: 'Database unavailable' } }));
  await page.getByRole('button', { name: '刷新', exact: true }).click();
  await expect(page.getByRole('alert')).toContainText('Database unavailable');
  await page.route('**/api/admin/tokens', (route) => route.fulfill({ status: 401, json: { error: 'Expired' } }));
  await page.getByRole('button', { name: '刷新', exact: true }).click();
  await expect(page.getByRole('heading', { name: '登录管理控制台' })).toBeVisible();
  await expect(page.getByRole('alert')).toContainText('管理员授权已失效');
});

test('fits a mobile viewport without horizontal page overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await login(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole('button', { name: /创建 Token/ }).click();
  await expect(page.getByRole('dialog')).toBeVisible();
});
