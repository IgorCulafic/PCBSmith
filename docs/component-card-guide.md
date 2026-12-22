# Writing a component card

A card is `ai_assets/components/<MPN>.json`, schema in `src/pcbsmith/components.py`
(`ComponentCard`). It holds what the datasheet says, never what is remembered. Good examples:
`AP2112K-3.3TRG1.json`, `USBLC6-2SC6.json`, `SN74HC595PW.json`.

1. **Read the pinned PDF** in `ai_assets/datasheets/` (text: `pypdf`; look at a rendered page when
   the pin drawing has no text). Every fact names its PDF page as `p<number>`, counted from 1 in the
   file, not the printed number. No page, no fact: leave it out and say so.
2. **`mpn`** is a full order code of the most common package, `symbol` and `footprint` are official
   KiCad names. `support_status` is `reviewed` only when every pin and limit was read on its page.
   Read the pinout from this maker's drawing for this package. Never carry it over from a
   related part: LMV431 is mirrored against TL431, and our flyback had it wrong for months.
3. **`pins`**: every pin of the KiCad symbol, with the datasheet's name for it. `function` is one of
   `power_in power_out gnd input output open_drain gpio enable reset feedback boot gate source drain
   base collector emitter anode cathode reference passive nc other`. `requirement`: `required`,
   `optional`, `nc_allowed`, `nc_reserved` or `must_tie` with `tie_class` `GND`. Say `optional`
   only when the datasheet allows the pin to stay open.
4. **`part_names`**: patterns (Python regex, whole text, case ignored) for numbers with exactly this
   pinout, and the packages from the `PACKAGES` table. The dangerous mistake is a pattern that is too
   wide: `BAT54`, `BAT54A`, `BAT54C`, `BAT54S` have different pinouts, `2N7002DW` is a dual part.
   - A generic name (`LM358`, `2N7002`) lists every package with that pinout, `orderable: false`.
   - A full order code that fixes the package has `orderable: true`.
   - `same_limits: false` for other makers' numbers that this datasheet does not cover.
   - The card's own `mpn` must match one of them. A device with different pinouts per package needs
     one card per package.
5. **`limits`** in SI units, each with a `limit_sources` entry. Worst case over temperature for
   what a design may rely on. Known names: `vcc_min_v vcc_max_v` (recommended supply), `vdd_*`,
   `vin_min_v vin_max_v vin_abs_max_v`, `vout_v vref_v dropout_v iout_max_a icc_typ_a icc_max_a
   icc_peak_a`, `cin_min_f cout_min_f`, `fsw_hz`, `theta_ja_c_per_w tj_max_c`, `io_max_v` (absolute
   highest input voltage) or `io_over_supply_v` (allowed above the supply), `input_high_min_v`,
   `cload_max_f`, `vds_max_v vgs_max_v id_max_a rds_on_ohm`,
   `vgs_drive_min_v` (lowest gate drive with a guaranteed on-resistance), `vceo_v ic_max_a`,
   `vrrm_v if_avg_a vf_v`, `vicm_min_v` (lowest linear input voltage above V-),
   `vicm_below_supply_v` (how far below the positive supply the inputs must stay; negative when they
   may go above it), `iadj_max_a` (adjust pin), `iload_min_a` (needed for regulation), `ika_min_a`.
   P-channel values are positive magnitudes. `vref_out_adj_v` is the reference of LM317 and 1117
   types, measured from output to adjust pin; `input_high_min_supply_ratio` a HIGH level given as a
   share of the supply. Where pins differ, the pin itself holds `supply_min_v`, `supply_max_v` or
   `io_max_v`.
6. **`demands`**: only connections the datasheet asks for in words, where a mistake breaks the
   circuit: `capacitor` or `resistor` from the pin to `ground`, `supply` or `pin:<n>` with
   min/max value; `not_tied` when the pin must be able to toggle; `boot_level` for strapping pins and
   the level needed for a normal start; `unused` for pins the module uses itself; `joined` when the pin must share a net with `pin:<n>`;
   `not_above` when its voltage must not exceed that of `pin:<n>`. Ordinary supply decoupling is rule 7.15 and is not repeated.
   `order_code` limits a demand to matching order numbers. A pin's `spi_data` (`SPI1 TX`) names the
   data line of the hardware SPI port it can be, only where the chip fixes that.
   Do not turn an application example into a demand unless the text requires it.
7. `description` ends with document number and revision. `source_url` and `sha256` are exact.

Check with `python tools/check_component_cards.py <MPN>`: it compares every fact with the text of
the cited page. Fix real problems; when the page shows the fact only in a drawing, look at the
rendered page and keep the locator.
