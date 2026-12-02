import { fireEvent, render, screen } from "@testing-library/react";
import { expect, test, vi } from "vitest";
import { DataGrid } from "./data-grid";

const columns = [
  { name: "country", type: "VARCHAR" },
  { name: "amount", type: "DECIMAL(12,2)" },
  { name: "amount", type: "DOUBLE" },
];

test("headers show names and types, and duplicate names stay separate", () => {
  render(<DataGrid label="Result" columns={columns} rowCount={3} getCell={() => null} />);
  const headers = screen.getAllByRole("columnheader");
  expect(headers).toHaveLength(3);
  expect(headers[0]?.textContent).toBe("countryvarchar");
  expect(headers[1]?.textContent).toBe("amountdecimal(12,2)");
  expect(headers[2]?.textContent).toBe("amountdouble");
});

test("clicking a header asks for a sort by column position, ascending first", () => {
  const onSortingChange = vi.fn();
  render(
    <DataGrid
      label="Result"
      columns={columns}
      rowCount={3}
      getCell={() => null}
      onSortingChange={onSortingChange}
    />,
  );
  const button = screen.getAllByRole("columnheader")[2]?.querySelector("button");
  if (!button) throw new Error("no sort button");
  fireEvent.click(button);
  expect(onSortingChange).toHaveBeenCalledWith([{ id: "2", desc: false }]);
});

test("the current sort shows in aria-sort", () => {
  render(
    <DataGrid
      label="Result"
      columns={columns}
      rowCount={3}
      getCell={() => null}
      sorting={[{ id: "1", desc: true }]}
      onSortingChange={() => {}}
    />,
  );
  const headers = screen.getAllByRole("columnheader");
  expect(headers[1]?.getAttribute("aria-sort")).toBe("descending");
  expect(headers[0]?.getAttribute("aria-sort")).toBe("none");
});

test("without a sort handler the headers can't sort", () => {
  render(<DataGrid label="Result" columns={columns} rowCount={3} getCell={() => null} />);
  const button = screen.getAllByRole("columnheader")[0]?.querySelector("button");
  expect(button?.disabled).toBe(true);
});

test("hidden columns aren't drawn", () => {
  render(
    <DataGrid
      label="Result"
      columns={columns}
      rowCount={3}
      getCell={() => null}
      columnVisibility={{ "1": false }}
    />,
  );
  expect(screen.getAllByRole("columnheader")).toHaveLength(2);
});

test("an empty result says so", () => {
  render(
    <DataGrid
      label="Result"
      columns={columns}
      rowCount={0}
      getCell={() => null}
      empty="Nothing."
    />,
  );
  expect(screen.getByText("Nothing.")).toBeTruthy();
});
