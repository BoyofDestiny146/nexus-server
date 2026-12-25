'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const {
    encodeProbe,
    parseProbe,
    tagMatches,
    buildPong,
    negotiateUdpProbe,
} = require('./udp_probe');

const KEY = Buffer.from('000102030405060708090a0b0c0d0e0f', 'hex');
const SSRC = Buffer.from('11223344', 'hex');

test('reference PING and PONG vectors match the published probe spec', () => {
    const ping = encodeProbe(0x02, KEY, SSRC, 1);
    const pong = encodeProbe(0x03, KEY, SSRC, 1);
    assert.equal(ping.toString('hex'), '02000010112233440000000000000001daef4dd63a34feb152d16095500e9506');
    assert.equal(pong.toString('hex'), '030000101122334400000000000000017cd8501761355f1009447bad2c4f8a56');
});

test('valid PING authenticates and becomes a PONG with the same sequence', () => {
    const ping = encodeProbe(0x02, KEY, SSRC, 1);
    const parsed = parseProbe(ping);
    assert.ok(parsed);
    assert.equal(parsed.type, 0x02);
    assert.equal(parsed.probeSeq, 1);
    assert.equal(tagMatches(KEY, parsed.header, parsed.tag), true);
    const pong = buildPong(parsed.header, KEY);
    assert.equal(pong.toString('hex'), '030000101122334400000000000000017cd8501761355f1009447bad2c4f8a56');
});

test('altered tag or short packet is rejected', () => {
    const ping = encodeProbe(0x02, KEY, SSRC, 1);
    ping[31] ^= 0xff;
    const parsed = parseProbe(ping);
    assert.ok(parsed);
    assert.equal(tagMatches(KEY, parsed.header, parsed.tag), false);
    assert.equal(parseProbe(Buffer.alloc(16)), null);
});

test('legacy hello without udp_probe stays disabled', () => {
    assert.deepEqual(negotiateUdpProbe(undefined), { ok: true, enabled: false });
    assert.deepEqual(negotiateUdpProbe({ mcp: true }), { ok: true, enabled: false });
    assert.deepEqual(negotiateUdpProbe({ udp_probe: false }), { ok: true, enabled: false });
    assert.deepEqual(negotiateUdpProbe({ udp_probe: true }), { ok: true, enabled: true });
});

test('non-boolean udp_probe is a negotiation error', () => {
    const result = negotiateUdpProbe({ udp_probe: 'yes' });
    assert.equal(result.ok, false);
    assert.equal(result.enabled, false);
});
