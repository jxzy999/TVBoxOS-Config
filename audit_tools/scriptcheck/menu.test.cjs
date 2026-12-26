'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {deflateSync} = require('node:zlib');
const {count} = require('./menu.cjs');

const rule = Buffer.from("throw Error('must not run'); const rule = {class_name:'A&B',class_url:'1&2'};");

test('plain and compressed declarations are parsed as text', () => {
    assert.deepEqual(count(rule, 'rule'), {status:'STATIC_RULE', groups:2});
    const packed = Buffer.from(deflateSync(rule).toString('base64'));
    assert.deepEqual(count(packed, 'zlib'), {status:'STATIC_RULE_ZLIB', groups:2});
});

test('only literal, complete one-to-one groups count', () => {
    for (const fields of [
        "class_name:getNames(),class_url:'1'",
        "class_name:'A&B',class_url:'1'",
        "class_name:'A&B',class_url:'1&1'",
        "class_name:'A&',class_url:'1&2'",
        "class_name:'A',class_url:'1',...dynamic",
        "class_name:'A',class_name:'B',class_url:'1'",
    ]) {
        assert.deepEqual(count(Buffer.from('var rule={' + fields + '}'), 'rule'),
            {status:'NO_STATIC_MENU', groups:0});
    }
});

test('invalid AST and bounded decompression', () => {
    assert.equal(count(Buffer.from('var rule={'), 'rule').status, 'RULE_AST_ERROR');
    const oversized = deflateSync(Buffer.alloc(2 * 1024 * 1024 + 1)).toString('base64');
    assert.equal(count(Buffer.from(oversized), 'zlib').status, 'RULE_AST_ERROR');
});

test('standalone menu must be returned by home', () => {
    const home = "async function home(){ const a=[{type_name:'A',type_id:'1'}];return JSON.stringify({class:a})}";
    assert.deepEqual(count(Buffer.from(home), 'home'), {status:'STATIC_HOME', groups:1});
    assert.equal(count(Buffer.from(home.replace('class:a','class:other')), 'home').groups, 0);
});
