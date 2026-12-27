import assert from "node:assert/strict";
import { test } from "node:test";
import { checkCancel, checkPlaceOrder, checkReplaceCart, isAffirmative, type LogEntry } from "../lib/gate";

const preview = (id = "cf_1", ack = false, total = 272): LogEntry => ({ kind: "tool", name: "preview_order", input: {}, output: { structuredContent: { confirmation_id: id, requires_high_value_ack: ack, restaurant_id: "R085", total_inr: total, items: [{ dish_id: "D1", quantity: 1 }] } } });
const user = (text: string): LogEntry => ({ kind: "user", text });

test("affirmative detection", () => {
  for (const t of ["yes", "Yes, place it", "ok go ahead", "confirm", "haan kar do"]) assert.ok(isAffirmative(t), t);
  for (const t of ["yes but make it 2", "no", "wait", "cancel", "change the dish", "what is the total?", ""]) assert.ok(!isAffirmative(t), t);
});

test("place_order blocked without preview", () => {
  assert.equal(checkPlaceOrder([user("order a dosa"), user("yes")], "cf_1").ok, false);
});
test("place_order blocked when preview and place happen in same turn (no user reply after preview)", () => {
  assert.equal(checkPlaceOrder([user("order a dosa"), preview()], "cf_1").ok, false);
});
test("place_order blocked for wrong confirmation id", () => {
  assert.equal(checkPlaceOrder([user("order"), preview("cf_1"), user("yes")], "cf_x").ok, false);
});
test("place_order blocked when user did not confirm", () => {
  assert.equal(checkPlaceOrder([user("order"), preview(), user("hmm what about the spice level?")], "cf_1").ok, false);
});
test("place_order blocked when cart changed after preview", () => {
  const add: LogEntry = { kind: "tool", name: "add_to_cart", input: {}, output: {} };
  assert.equal(checkPlaceOrder([user("order"), preview(), add, user("yes")], "cf_1").ok, false);
});
test("place_order allowed after preview + explicit yes; high value ack follows the preview", () => {
  const v = checkPlaceOrder([user("order"), preview("cf_1", true), user("yes")], "cf_1");
  assert.ok(v.ok && v.ackHighValue);
});
test("replace_cart only after mismatch + user agreement", () => {
  const mism: LogEntry = { kind: "tool", name: "add_to_cart", input: {}, output: { structuredContent: { error: { code: "CART_RESTAURANT_MISMATCH" } } } };
  assert.equal(checkReplaceCart([user("add"), mism]).ok, false);
  assert.equal(checkReplaceCart([user("add"), mism, user("yes start fresh")]).ok, true);
  assert.equal(checkReplaceCart([user("add"), user("yes")]).ok, false);
});
test("cancel only on user request", () => {
  assert.equal(checkCancel([user("where is my order")]).ok, false);
  assert.equal(checkCancel([user("please cancel my order")]).ok, true);
});

test("re-preview of the identical cart after the user said yes still counts as confirmed", () => {
  const v = checkPlaceOrder([user("order"), preview("cf_1"), user("yes"), preview("cf_2")], "cf_2");
  assert.ok(v.ok);
});
test("re-preview with a different total does NOT inherit the earlier yes", () => {
  const v = checkPlaceOrder([user("order"), preview("cf_1", false, 272), user("yes"), preview("cf_2", false, 540)], "cf_2");
  assert.equal(v.ok, false);
});
test("re-preview inside one turn without any user reply is still blocked", () => {
  assert.equal(checkPlaceOrder([user("order"), preview("cf_1"), preview("cf_2")], "cf_2").ok, false);
});

test("identical re-preview is accepted even if the agent re-added the same item before it", () => {
  const add: LogEntry = { kind: "tool", name: "add_to_cart", input: {}, output: {} };
  const v = checkPlaceOrder([user("order"), preview("cf_1"), user("yes"), add, preview("cf_2")], "cf_2");
  assert.ok(v.ok);
});