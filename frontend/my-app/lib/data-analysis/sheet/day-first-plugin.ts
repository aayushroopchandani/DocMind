import {
  CellValueType,
  Injector,
  isTextFormat,
  Plugin,
  setDependencies,
  toDisposable,
  UniverInstanceType,
} from "@univerjs/core";
import {
  AFTER_CELL_EDIT,
  SheetInterceptorService,
} from "@univerjs/preset-sheets-core";
import { clearDate } from "@/lib/data-analysis/sheet/day-first";

/**
 * Reads typed dates with the day first.
 *
 * Univer always takes 05/01/2025 for 1 May and leaves 13/01/2025 as text. For someone
 * who writes the day first, both are in January. So this turns them into 2025-01-05 and
 * 2025-01-13 before Univer looks at them. This is P31 in docs/known-problems.md.
 */
export class DayFirstPlugin extends Plugin {
  static override pluginName = "docmind-day-first";
  static override type = UniverInstanceType.UNIVER_SHEET;

  constructor(
    _config: unknown,
    protected readonly _injector: Injector,
  ) {
    super();
  }

  override onReady(): void {
    const { writeCellInterceptor } = this._injector.get(SheetInterceptorService);
    this.disposeWithMe(
      toDisposable(
        writeCellInterceptor.intercept(AFTER_CELL_EDIT, {
          // Univer's own one has priority 0.
          priority: 1,
          handler: (cell, { worksheet, row, col }, next) => {
            const style = worksheet.getComposedCellStyle(row, col);
            const staysText =
              cell?.t === CellValueType.FORCE_STRING || isTextFormat(style?.n?.pattern);
            if (typeof cell?.v !== "string" || staysText) return next(cell);
            return next({ ...cell, v: clearDate(cell.v) });
          },
        }),
      ),
    );
  }
}

// The first argument is the configuration, so the injector is the second one.
setDependencies(DayFirstPlugin, [Injector], 1);
