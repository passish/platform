import { afterEach, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import "@testing-library/jest-dom/vitest";
import axe from "axe-core";
import { App } from "./App";

afterEach(cleanup);
it("communicates foundation status and provides keyboard landmarks", () => {
  render(<App />);
  expect(screen.getByRole("heading", {level: 1})).toHaveTextContent("Engineering foundation");
  expect(screen.getByRole("link", {name: "Skip to content"})).toHaveAttribute("href", "#main");
  expect(screen.getByRole("main")).toHaveAttribute("id", "main");
  expect(screen.getByText(/Product capabilities are not implemented/)).toBeVisible();
});
it("has no automated semantic accessibility violations", async () => {
  const {container} = render(<App />);
  const result = await axe.run(container, {rules: {"color-contrast": {enabled: false}}});
  expect(result.violations).toEqual([]);
});
