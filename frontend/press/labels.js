export const paperNames = {cotton: "棉纸", rag: "破布浆纸"};
export const binderStates = {draft: "拼版中", issued: "已出册"};
export const groupName = label => label === null ? "待辨识" : label < 0 ? "离群压痕" : "簇 " + (label + 1);

export const featureLabels = Object.freeze({
  depth_um: "压深",
  lateral_mm: "横移",
  pin_mm: "针位",
});

export const featureUnits = Object.freeze({
  depth_um: "μm",
  lateral_mm: "mm",
  pin_mm: "mm",
});

export const featureOrder = Object.freeze(["depth_um", "lateral_mm", "pin_mm"]);

export function formatNumber(value, digits = 3) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return number.toFixed(digits).replace(/\.?0+$/, "");
}
