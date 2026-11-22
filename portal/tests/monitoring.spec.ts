import { expect, test } from '@playwright/test';

test('configures shared sampling, displays Docker failures and resource readings', async ({ page }) => {
  let config = { enabled: ['cpu', 'memory', 'disks', 'network'], interval_seconds: 5, disk_paths: ['/'], interfaces: [] as string[] };
  let saveFailure = false;
  let stale = false;
  let updated = false;
  await page.route('**/api/admin/**', async (route) => {
    const path = new URL(route.request().url()).pathname.replace('/api/admin', '');
    if (path === '/session') return route.fulfill({ json: { role: 'admin', peer_ip: '127.0.0.1' } });
    if (path === '/status') return route.fulfill({ json: {
      uid: 1000, load_average: [0, 0, 0], disk_free_bytes: 1000, workspace: '/tmp',
      exec_enabled: false, files_write_enabled: false, deploy_enabled: false, active_jobs: 0,
    } });
    if (path === '/tokens' || path === '/jobs') return route.fulfill({ json: [] });
    if (path === '/monitoring/config') {
      if (saveFailure) return route.fulfill({ status: 422, json: { error: 'Invalid monitoring config' } });
      config = route.request().postDataJSON();
      return route.fulfill({ json: config });
    }
    if (path === '/monitoring') {
      const block = (name: string, data: unknown) => config.enabled.includes(name)
        ? { status: 'ok', data, error: null } : { status: 'disabled', data: null, error: null };
      const now = Date.now() / 1000;
      return route.fulfill({ json: {
        config, stale, collector_error: null,
        history: [{ time: now - 5, cpu: null, memory: 30 }, { time: now, cpu: 25, memory: 40 }],
        sample: config.enabled.length ? {
          started_at: now, finished_at: now,
          cpu: block('cpu', { percent: updated ? 32 : 25, logical_cpus: 4, load_average: [1, 2, 3] }),
          memory: block('memory', { total: 10000, available: 6000, used: 4000, percent: 40, swap_total: 0, swap_used: 0, swap_percent: 0 }),
          disks: block('disks', { items: [{ path: '/', total: 10000, used: 2000, free: 8000, percent: 20, error: null }] }),
          network: block('network', { items: [{
            name: 'eth0', rx_bytes: 2048, tx_bytes: 1024, rx_per_second: 512, tx_per_second: null,
            is_up: true, errors: 0, drops: 0, error: null,
          }] }),
          docker: { status: config.enabled.includes('docker') ? 'error' : 'disabled', data: null,
            error: config.enabled.includes('docker') ? 'Docker socket permission denied' : null },
        } : null,
      } });
    }
    return route.fulfill({ status: 404, json: { error: 'Unknown endpoint' } });
  });
  await page.goto('/portal/');
  await page.getByLabel('管理员 Token', { exact: true }).fill('mock-admin');
  await page.getByRole('button', { name: /进入控制台/ }).click();
  await page.getByRole('button', { name: /资源监控/ }).click();
  await expect(page.getByRole('region', { name: 'CPU监控' })).toContainText('25.0%');
  await expect(page.getByRole('region', { name: '网络监控' })).toContainText('512 B/s');
  await expect(page.getByRole('region', { name: '网络监控' })).toContainText('等待采样');
  updated = true;
  await expect(page.getByRole('region', { name: 'CPU监控' })).toContainText('32.0%');
  await page.getByRole('button', { name: '配置采集项' }).click();
  const dialog = page.getByRole('dialog', { name: '监控采集设置' });
  await dialog.getByRole('checkbox', { name: 'Docker', exact: true }).check();
  await dialog.getByRole('checkbox', { name: 'CPU', exact: true }).uncheck();
  await dialog.getByLabel('采集周期（秒）').fill('10');
  await dialog.getByLabel('磁盘路径（每行一个绝对路径）').fill('/\n/home');
  saveFailure = true;
  await dialog.getByRole('button', { name: '保存监控配置' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Invalid monitoring config');
  saveFailure = false;
  await dialog.getByRole('button', { name: '保存监控配置' }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'CPU监控' })).toHaveCount(0);
  await expect(page.getByRole('region', { name: 'Docker监控' })).toContainText('permission denied');
  expect(config.disk_paths).toEqual(['/', '/home']);
  expect(config.interval_seconds).toBe(10);
  stale = true;
  await page.getByRole('button', { name: '刷新监控' }).click();
  await expect(page.getByText(/采样已过期/)).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole('button', { name: '配置采集项' }).click();
  for (const checkbox of await dialog.getByRole('checkbox').all()) await checkbox.uncheck();
  await dialog.getByRole('button', { name: '保存监控配置' }).click();
  await expect(page.getByText(/全部监控已关闭/)).toBeVisible();
});
