type Data = Record<string, unknown>;
const detailKeys = ["partId", "quantity", "unitPrice"];

export function lineField(field: string) {
  const match = field.match(/^orderDetail\[(\d+)\]\.(partId|quantity|unitPrice)$/);
  if (!match || Number(match[1]) >= 200) return null;
  return { index: Number(match[1]), key: match[2] };
}

export function orderFields(missing: string[]) {
  const fields = new Set<string>();
  for (const key of missing) {
    if (lineField(key)) fields.add(key);
    else if (key.startsWith("orderDetail")) {
      detailKeys.forEach(k => fields.add(`orderDetail[0].${k}`));
    } else if (detailKeys.includes(key)) fields.add(`orderDetail[0].${key}`);
    else fields.add(key);
  }
  return Array.from(fields);
}

export function buildSupplement(extracted: Data, values: Record<string, string>) {
  const result: Data = Object.create(null);
  const rows: Data[] = Array.isArray(extracted.orderDetail)
    ? extracted.orderDetail.map(row => ({ ...row })) : [];
  for (const [field, raw] of Object.entries(values)) {
    const line = lineField(field);
    const key = line?.key ?? field;
    const value = raw.trim();
    if (!value) throw new Error("请填写所有必填项");
    if (key.endsWith("_confirm")) {
      if (value !== "true") throw new Error("请先勾选风险确认项");
      result[key] = true;
    } else if (line || key === "supplierId") {
      const n = Number(value);
      if (key === "unitPrice" ? !/^\d+(\.\d{1,2})?$/.test(value) || !Number.isFinite(n) || n <= 0
          : !Number.isSafeInteger(n) || n < 1) {
        throw new Error("编号和数量应为正整数，单价应大于零且最多两位小数");
      }
      if (line) {
        rows[line.index] = { ...rows[line.index], [key]: n };
        result.orderDetail = rows;
      } else result[key] = n;
    } else {
      result[key] = value;
    }
  }
  return result;
}
