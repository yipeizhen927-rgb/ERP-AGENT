import assert from "node:assert/strict";
import { test } from "node:test";
import { buildSupplement, orderFields } from "../src/lib/order-form.ts";
import { SSEParser } from "../src/lib/sse-parser.ts";

const draft = {
  orderDetail: [
    { partId: 231, quantity: 50, unitPrice: 12.5 },
    { partId: 245, quantity: 20, unitPrice: 48.8 },
  ],
};

test("补充收货仓库不覆盖多行明细", () => {
  const patch = buildSupplement(draft, { warehouseLocation: "二号库" });
  assert.deepEqual(Object.keys(patch), ["warehouseLocation"]);
  const order = { ...draft, ...patch };
  assert.equal(order.orderDetail.reduce((sum, item) => sum + item.unitPrice * item.quantity, 0), 1601);
});

test("只补充第二行时保留所有物料和未更改的字段", () => {
  const fields = orderFields(["orderDetail[1].quantity"]);
  assert.deepEqual(fields, ["orderDetail[1].quantity"]);
  const patch = buildSupplement(draft, { [fields[0]]: "22" });
  assert.deepEqual(patch.orderDetail, [draft.orderDetail[0], { ...draft.orderDetail[1], quantity: 22 }]);
  assert.equal(draft.orderDetail[1].quantity, 20);
});

test("无效单价和数量不能提交", () => {
  for (const value of ["-1", "2.345", "0", "NaN", "1e9"]) {
    assert.throws(() => buildSupplement({}, { "orderDetail[0].unitPrice": value }));
  }
  assert.throws(() => buildSupplement({}, { "orderDetail[0].quantity": "2.2" }));
});

test("逐字符切分 CRLF、中文和结尾事件，保留服务端错误", () => {
  const stream = 'event: token\r\ndata: {"content":"采购"}\r\n\r\nevent: error\r\ndata: {"message":"中断","type":"done"}';
  const parser = new SSEParser();
  const events = [...stream].flatMap(chunk => parser.parse(chunk)).concat(parser.flush());
  assert.deepEqual(events, [{ type: "token", content: "采购" }, { type: "error", message: "中断" }]);
});

test("流式审批事件在任意边界断开都只产生一张卡", () => {
  const text = 'event: interrupt\ndata: {"interrupt_id":"abcd"}\n\nevent: done\ndata: {"interrupted":true}\n\n';
  for (let i = 0; i < text.length; i++) {
    const parser = new SSEParser();
    const events = parser.parse(text.slice(0, i)).concat(parser.parse(text.slice(i)), parser.flush());
    assert.deepEqual(events, [{ type: "interrupt", interrupt_id: "abcd" }, { type: "done", interrupted: true }]);
  }
});
