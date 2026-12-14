import type { PinItem } from "@/features/pins/order";
import type { PinRepository } from "@/features/pins/repository";
import { apiFetch, jsonRequest } from "@/lib/api/client";

const ENDPOINT = "/api/backend/pins";

/** The pins API keeps the pre-rename type name "project" for matters. */
type WirePin = { type: "conversation" | "project"; id: string };

export const toWire = (item: PinItem): WirePin =>
  item.type === "matter"
    ? { ...item, type: "project" }
    : { ...item, type: item.type };

export const fromWire = (item: WirePin): PinItem =>
  item.type === "project"
    ? { ...item, type: "matter" }
    : { ...item, type: item.type };

export const httpPinRepository: PinRepository = {
  persistence: "http",
  async list() {
    return (await apiFetch<WirePin[]>(ENDPOINT)).map(fromWire);
  },
  async replace(items) {
    const saved = await apiFetch<WirePin[]>(
      ENDPOINT,
      jsonRequest({ items: items.map(toWire) }, { method: "PUT" }),
    );
    return saved.map(fromWire);
  },
  async toggle(target) {
    const saved = await apiFetch<WirePin[]>(
      `${ENDPOINT}/toggle`,
      jsonRequest(toWire(target), { method: "POST" }),
    );
    return saved.map(fromWire);
  },
};
