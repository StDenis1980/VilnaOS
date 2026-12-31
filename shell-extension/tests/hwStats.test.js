// SPDX-License-Identifier: GPL-3.0-or-later
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    HwSampler, History, INDICATORS, attention, cpuPercent, parseCpuStat, parseDiskstats, parseMeminfo, parseNetDev,
    parsePressure, HeatWatch, LIMITS, hotFrom,
} from '../vilna@stdenis1980.github.io/lib/hwStats.js';

// A fake /proc and /sys: path -> text. A directory is the set of names under it.
function fakeEnv(files, fs = {size: 500e9, free: 300e9}) {
    return {
        files,
        read: p => (p in files ? files[p] : null),
        list: p => {
            const prefix = p.endsWith('/') ? p : `${p}/`;
            return [...new Set(Object.keys(files).filter(k => k.startsWith(prefix)).map(k => k.slice(prefix.length).split('/')[0]))];
        },
        fsInfo: () => fs,
    };
}

const stat = (busy, idle) => `cpu  ${busy} 0 0 ${idle} 0 0 0 0 0 0\ncpu0 1 0 0 1 0 0 0 0 0 0\ncpu1 1 0 0 1 0 0 0 0 0 0\n`;

test('processor load is the busy share of the time between two readings', () => {
    const a = parseCpuStat(stat(100, 900));
    const b = parseCpuStat(stat(150, 950));
    assert.equal(cpuPercent(a, b), 50);
    assert.equal(a.cores, 2);
    assert.equal(cpuPercent(null, b), null, 'no load from a single reading');
    assert.equal(cpuPercent(a, a), null, 'no time passed');
});

test('memory counts what is available, not what is free, and swap use', () => {
    const m = parseMeminfo('MemTotal: 16000000 kB\nMemFree: 500000 kB\nMemAvailable: 6000000 kB\nSwapTotal: 8000000 kB\nSwapFree: 6000000 kB\n');
    assert.equal(m.used, 10000000 * 1024);
    assert.equal(m.swapUsed, 2000000 * 1024);
    assert.equal(parseMeminfo(''), null);
    assert.equal(parsePressure('some avg10=12.50 avg60=1 avg300=0 total=1\nfull avg10=3.00'), 12.5);
    assert.equal(parsePressure(''), null);
});

test('network counts real adapters only, not loopback, tunnels or containers', () => {
    const line = (n, rx, tx) => ` ${n}: ${rx} 1 0 0 0 0 0 0 ${tx} 1 0 0 0 0 0 0\n`;
    const text = 'Inter-|   Receive\n face |bytes\n' + line('lo', 999, 999) + line('wlp2s0', 100, 40) + line('tun0', 77, 77)
        + line('docker0', 5, 5) + line('enp3s0', 10, 4);
    assert.deepEqual(parseNetDev(text), {rx: 110, tx: 44});
    assert.equal(parseNetDev(line('lo', 1, 1)), null);
});

test('disk speed counts whole disks, so a partition is not counted twice', () => {
    const row = (name, r, w) => `   8 0 ${name} 1 0 ${r} 0 1 0 ${w} 0 0 0 0\n`;
    const text = row('nvme0n1', 100, 50) + row('nvme0n1p2', 100, 50) + row('loop0', 9, 9) + row('zram0', 9, 9);
    assert.deepEqual(parseDiskstats(text), {read: 100 * 512, write: 50 * 512});
});

test('rates need two readings and are per second', () => {
    const env = fakeEnv({
        '/proc/stat': stat(100, 900),
        '/proc/net/dev': ' eth0: 1000 1 0 0 0 0 0 0 500 1 0 0 0 0 0 0\n',
    });
    const s = new HwSampler(env, ['cpu', 'net']);
    const first = s.sample(0);
    assert.equal(first.cpu.percent, null);
    assert.equal(first.net.rxBps, null);
    env.files['/proc/stat'] = stat(150, 950);
    env.files['/proc/net/dev'] = ' eth0: 3000 1 0 0 0 0 0 0 900 1 0 0 0 0 0 0\n';
    const second = s.sample(2000);
    assert.equal(second.cpu.percent, 50);
    assert.equal(second.net.rxBps, 1000);
    assert.equal(second.net.txBps, 200);
});

test('an indicator that is turned off is not read at all', () => {
    const env = fakeEnv({'/proc/stat': stat(1, 1)});
    const asked = [];
    const spy = {...env, read: p => (asked.push(p), env.read(p)), list: p => (asked.push(p), env.list(p)),
        fsInfo: p => (asked.push(`fs:${p}`), env.fsInfo(p))};
    const s = new HwSampler(spy, ['mem']);
    const out = s.sample(0);
    assert.deepEqual(Object.keys(out), ['mem']);
    assert.deepEqual(asked.filter(p => p !== '/proc/meminfo' && p !== '/proc/pressure/memory'), []);
    assert.deepEqual(new HwSampler(spy, []).sample(0), {});
    assert.equal(INDICATORS.length, 8);
});

test('a pause does not leave an average over the pause', () => {
    const env = fakeEnv({'/proc/stat': stat(100, 900)});
    const s = new HwSampler(env, ['cpu']);
    s.sample(0);
    s.reset();
    env.files['/proc/stat'] = stat(900, 900);
    assert.equal(s.sample(60000).cpu.percent, null);
});

test('graphics: AMD gives load and clock, Intel only the clock, and a missing card nothing', () => {
    const amd = new HwSampler(fakeEnv({
        '/sys/class/drm/card0/device/vendor': '0x1002\n',
        '/sys/class/drm/card0/device/gpu_busy_percent': '37\n',
        '/sys/class/drm/card0/device/hwmon/hwmon3/freq1_input': '1500000000\n',
        '/sys/class/drm/card0-eDP-1/status': 'connected',
    }), ['gpu']).sample(0).gpu;
    assert.deepEqual(amd, {kind: 'amd', percent: 37, freqMhz: 1500});

    const intel = new HwSampler(fakeEnv({
        '/sys/class/drm/card0/device/vendor': '0x8086\n', '/sys/class/drm/card0/gt_cur_freq_mhz': '350\n',
    }), ['gpu']).sample(0).gpu;
    assert.deepEqual(intel, {kind: 'intel', percent: null, freqMhz: 350});

    assert.equal(new HwSampler(fakeEnv({}), ['gpu']).sample(0).gpu, null);
});

test('NPU: Intel gives its busy time, AMD is only present, no NPU is null', () => {
    const files = {
        '/sys/class/accel/accel0/device/uevent': 'DRIVER=intel_vpu\n',
        '/sys/class/accel/accel0/device/npu_busy_time_us': '1000000\n',
        '/sys/class/accel/accel0/device/npu_memory_utilization': '120000000\n',
    };
    const env = fakeEnv(files);
    const s = new HwSampler(env, ['npu']);
    assert.equal(s.sample(0).npu.percent, null);
    files['/sys/class/accel/accel0/device/npu_busy_time_us'] = '1500000\n';
    const npu = s.sample(2000).npu;
    assert.equal(npu.percent, 25);
    assert.equal(npu.memoryBytes, 120000000);

    const amd = new HwSampler(fakeEnv({'/sys/class/accel/accel0/device/uevent': 'DRIVER=amdxdna\n'}), ['npu']).sample(0).npu;
    assert.deepEqual(amd, {kind: 'amd', percent: null, memoryBytes: null});
    assert.equal(new HwSampler(fakeEnv({}), ['npu']).sample(0).npu, null);
});

test('temperature comes from the processor sensor, not from any hwmon', () => {
    const env = fakeEnv({
        '/sys/class/hwmon/hwmon0/name': 'nvme\n', '/sys/class/hwmon/hwmon0/temp1_input': '31000\n',
        '/sys/class/hwmon/hwmon1/name': 'coretemp\n', '/sys/class/hwmon/hwmon1/temp1_input': '54250\n',
    });
    assert.equal(new HwSampler(env, ['temp']).sample(0).temp.celsius, 54);
    assert.equal(new HwSampler(fakeEnv({}), ['temp']).sample(0).temp.celsius, null);
});

test('battery: charge, state and wear; none on a desktop', () => {
    const env = fakeEnv({
        '/sys/class/power_supply/BAT0/capacity': '78\n', '/sys/class/power_supply/BAT0/status': 'Discharging\n',
        '/sys/class/power_supply/BAT0/energy_full': '40000000\n', '/sys/class/power_supply/BAT0/energy_full_design': '50000000\n',
        '/sys/class/power_supply/AC/online': '0\n',
    });
    assert.deepEqual(new HwSampler(env, ['battery']).sample(0).battery, {percent: 78, status: 'discharging', healthPercent: 80});
    assert.equal(new HwSampler(fakeEnv({'/sys/class/power_supply/AC/online': '1'}), ['battery']).sample(0).battery, null);
});

test('attention names only what is wrong, with the same limits as Gloxi', () => {
    const fine = {
        disk: {total: 500e9, free: 300e9}, mem: {total: 16e9, available: 8e9, swapTotal: 8e9, swapUsed: 0, waitingPercent: 0},
        battery: {percent: 80, status: 'charging', healthPercent: 90}, temp: {celsius: 50},
    };
    assert.deepEqual(attention(fine), []);
    const bad = {
        disk: {total: 500e9, free: 20e9}, mem: {total: 16e9, available: 8e9, swapTotal: 8e9, swapUsed: 6e9, waitingPercent: 15},
        battery: {percent: 10, status: 'discharging', healthPercent: 60}, temp: {celsius: 99, hot: true},
    };
    assert.deepEqual(attention(bad).map(a => a.kind).sort(),
        ['battery_low', 'battery_worn', 'disk_almost_full', 'slow_for_memory', 'swap_busy', 'too_hot']);
    // Under 5 GiB is wrong even on a huge disk.
    assert.deepEqual(attention({disk: {total: 4e12, free: 4e9}}).map(a => a.kind), ['disk_almost_full']);
    // A turned-off indicator is missing from the sample and so cannot raise a warning.
    assert.deepEqual(attention({}), []);
});

// Feeds the watch one reading every 2 s and returns what it says at the end.
function feeder(watch) {
    let t = 0;
    const run = (celsius, ms, critical = 100) => {
        let hot = false;
        for (const end = t + ms; t <= end; t += 2_000)
            hot = watch.update(celsius, critical, t);
        return hot;
    };
    run.pause = ms => {
        t += ms;
    };
    return run;
}

test('a short jump says nothing, heat near the limit warns soon', () => {
    const run = feeder(new HeatWatch());
    assert.equal(run(97, 10_000), false);
    assert.equal(run(60, 10_000), false);
    assert.equal(run(96, 20_000), false);
    assert.equal(run(96, 20_000), true);
    // Stays shown a little below, then goes away.
    assert.equal(run(92, 2_000), true);
    assert.equal(run(75, 2_000), false);
});

test('lasting heat below the limit warns after some minutes, also after a pause', () => {
    const run = feeder(new HeatWatch());
    assert.equal(run(90, 120_000), false);
    assert.equal(run(90, 120_000), true);
    run.pause(3_600_000);
    assert.equal(run(90, 2_000), false);
});

test('the warning temperatures follow the sensor limit, with a fallback', () => {
    const [near] = LIMITS.temperatureRules;
    assert.ok(hotFrom(110, near) > hotFrom(100, near));
    assert.ok(hotFrom(100, near) < 100);
    for (const bogus of [null, 0, 65261])
        assert.equal(hotFrom(bogus, near), hotFrom(LIMITS.temperatureCriticalC, near));
});

test('the sampler reads the critical temperature and warns after it holds', () => {
    const env = fakeEnv({
        '/sys/class/hwmon/hwmon0/name': 'coretemp\n', '/sys/class/hwmon/hwmon0/temp1_input': '86000\n',
        '/sys/class/hwmon/hwmon0/temp1_crit': '90000\n',
    });
    const sampler = new HwSampler(env, ['temp']);
    let sample;
    for (let t = 0; t <= 40_000; t += 2_000)
        sample = sampler.sample(t);
    assert.deepEqual(attention(sample).map(a => a.kind), ['too_hot']);
});

test('history keeps the last 60 readings', () => {
    const h = new History(3);
    [1, 2, 3, 4].forEach(v => h.push(v));
    assert.deepEqual(h.values, [2, 3, 4]);
    h.clear();
    assert.deepEqual(h.values, []);
});

test('the full monitor is the first installed one, none when none is', async () => {
    const {MONITOR_APPS, pickMonitor} = await import('../vilna@stdenis1980.github.io/lib/hwStats.js');
    assert.equal(pickMonitor(() => false), null);
    assert.equal(pickMonitor(id => id === MONITOR_APPS[1] || id === MONITOR_APPS[2]), MONITOR_APPS[1]);
    assert.equal(pickMonitor(() => true), MONITOR_APPS[0]);
});

// The card and Gloxi (mcp/hardware, health()) must call the same things wrong.
test('the limits of the card are those of hardware_health', async () => {
    const {readFileSync} = await import('node:fs');
    const {LIMITS} = await import('../vilna@stdenis1980.github.io/lib/hwStats.js');
    const py = readFileSync(new URL('../../mcp/hardware/src/vilna_mcp_hardware/sysinfo.py', import.meta.url), 'utf8');
    const num = name => Number(py.match(new RegExp(`^${name} = ([0-9.]+)`, 'm'))?.[1]);
    assert.equal(LIMITS.diskFreeFraction, num('LOW_DISK_FRACTION'));
    assert.equal(LIMITS.diskFreeBytes, num('LOW_DISK_GIB') * 1024 ** 3);
    assert.equal(LIMITS.memoryAvailableFraction, num('LOW_MEMORY_FRACTION'));
    assert.equal(LIMITS.batteryHealthPercent, num('WORN_BATTERY_PERCENT'));
    assert.match(py, /waiting_for_memory_percent", 0\) >= 10/);
    assert.equal(LIMITS.memoryWaitingPercent, 10);
    assert.match(py, /swap_used_gib"\] > mem\["swap_total_gib"\] \/ 2/);
    assert.equal(LIMITS.swapUsedFraction, 0.5);
});
