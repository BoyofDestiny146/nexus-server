'use strict';

const crypto = require('crypto');

const PROBE_PING = 0x02;
const PROBE_PONG = 0x03;
const PROBE_LEN = 32;

function encodeProbe(kind, key, ssrc, probeSeq) {
    if (kind !== PROBE_PING && kind !== PROBE_PONG) {
        throw new Error('invalid probe type');
    }
    if (!Buffer.isBuffer(key) || key.length !== 16) {
        throw new Error('invalid key');
    }
    if (!Buffer.isBuffer(ssrc) || ssrc.length !== 4) {
        throw new Error('invalid ssrc');
    }
    if (!Number.isInteger(probeSeq) || probeSeq < 1 || probeSeq > 0xffffffff) {
        throw new Error('invalid probe sequence');
    }
    const header = Buffer.alloc(16);
    header.writeUInt8(kind, 0);
    header.writeUInt8(0, 1);
    header.writeUInt16BE(16, 2);
    ssrc.copy(header, 4);
    header.writeUInt32BE(0, 8);
    header.writeUInt32BE(probeSeq, 12);
    const tag = crypto.createHmac('sha256', key).update(header).digest().subarray(0, 16);
    return Buffer.concat([header, tag]);
}

function parseProbe(message) {
    if (!Buffer.isBuffer(message) || message.length !== PROBE_LEN) {
        return null;
    }
    const type = message.readUInt8(0);
    if (type !== PROBE_PING && type !== PROBE_PONG) {
        return null;
    }
    if (message.readUInt8(1) !== 0) {
        return null;
    }
    if (message.readUInt16BE(2) !== 16) {
        return null;
    }
    if (message.readUInt32BE(8) !== 0) {
        return null;
    }
    const probeSeq = message.readUInt32BE(12);
    if (probeSeq === 0) {
        return null;
    }
    return {
        type,
        ssrc: message.subarray(4, 8),
        probeSeq,
        header: message.subarray(0, 16),
        tag: message.subarray(16, 32),
    };
}

function tagMatches(key, header, tag) {
    if (!Buffer.isBuffer(key) || key.length !== 16) {
        return false;
    }
    const expected = crypto.createHmac('sha256', key).update(header).digest().subarray(0, 16);
    return tag.length === 16 && crypto.timingSafeEqual(expected, tag);
}

function buildPong(pingHeader, key) {
    const header = Buffer.from(pingHeader);
    header.writeUInt8(PROBE_PONG, 0);
    const tag = crypto.createHmac('sha256', key).update(header).digest().subarray(0, 16);
    return Buffer.concat([header, tag]);
}

function negotiateUdpProbe(features) {
    if (features == null) {
        return { ok: true, enabled: false };
    }
    if (typeof features !== 'object' || Array.isArray(features)) {
        return { ok: false, enabled: false, error: 'features must be an object' };
    }
    if (!Object.prototype.hasOwnProperty.call(features, 'udp_probe')) {
        return { ok: true, enabled: false };
    }
    if (typeof features.udp_probe !== 'boolean') {
        return { ok: false, enabled: false, error: 'udp_probe must be a boolean' };
    }
    return { ok: true, enabled: features.udp_probe === true };
}

module.exports = {
    PROBE_PING,
    PROBE_PONG,
    PROBE_LEN,
    encodeProbe,
    parseProbe,
    tagMatches,
    buildPong,
    negotiateUdpProbe,
};
