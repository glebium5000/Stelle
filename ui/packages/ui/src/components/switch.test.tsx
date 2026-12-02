import { fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { expect, test } from "vitest";
import { Switch } from "./switch";

function Controlled() {
  const [on, setOn] = useState(false);
  return <Switch aria-label="Write" checked={on} onCheckedChange={setOn} />;
}

test("a switch toggles and reports its state", () => {
  render(<Controlled />);
  const control = screen.getByRole("switch", { name: "Write" });
  expect(control.getAttribute("aria-checked")).toBe("false");
  fireEvent.click(control);
  expect(control.getAttribute("aria-checked")).toBe("true");
});
