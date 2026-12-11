# West Africa power data: rebuilding Ember's emissions figures for the 15 ECOWAS countries

A small, reproducible Python pipeline that downloads Ember's yearly electricity
data for West Africa, runs data-quality checks, and rebuilds Ember's reported
emissions intensity from the fuel mix to see what assumptions sit behind it.

## Key findings (data to 2024)

1. **Ghana's power got much dirtier per kWh as it grew.** Generation rose from
   7.2 TWh in 2000 to 24.3 TWh in 2024. Hydro fell from 91% to 35% of output and
   gas rose from zero to 61%. Reported emissions intensity rose from about 80 to
   469 gCO2e/kWh, and the shift to gas accounts for almost all of it.
2. **The data is internally consistent.** Across all 375 country-years from 2000
   to 2024, sources add up to total generation, and generation plus net imports
   equals demand, within rounding.
3. **Ember's intensity figures can be rebuilt almost exactly.** Using the factors
   in Ember's methodology plus one fixed gas factor per country, the pipeline
   reproduces reported intensity within 2% for country-years covering 96% of
   the region's generation (median error 0.3% for systems above 0.5 TWh). The
   larger misses are tiny systems where the source data is rounded.
4. **Ghana's gas power carries the highest emission factor in the region.** The
   gas factor implied for Ghana is about 722 gCO2e/kWh, against 652 for Nigeria,
   589 for Benin, 582 for Togo and 558 for Cote d'Ivoire, and 490 for the IPCC
   global median. Ember takes gas factors from a lifecycle study (Jordaan et al.
   2022) that includes upstream methane. Each country's implied factor is close to
   flat over time (Ghana: 714 to 724).

![Ghana intensity check](outputs/figures/ghana_intensity_check.png)
![Gas factor implied](outputs/figures/gas_factor_needed.png)

### What this means for users of the data

- Ghana's intensity series moves only when the fuel mix moves. Because the gas
  factor is fixed, the series cannot show changes in plant efficiency, in the
  source of gas supply, or in liquid fuel burned in dual-fuel plants that are
  classed as gas. Ember's
  methodology notes this limitation for gas factors in general.
- Ghana's high factor is the single biggest assumption in its emissions number.
  At the IPCC median instead, Ghana's 2024 intensity would be about 325 rather
  than 469 gCO2e/kWh. Anyone using the series for policy should know that.
- Open question: why Ghana's lifecycle gas factor is so much higher than its
  neighbours'. Testing it would need the country inputs behind Jordaan et al.
  and plant-level data from Ghana's Energy Commission.

### How the first version got this wrong

The first version of the intensity check used IPCC median factors for every
country and "found" that Ghana's reported emissions were far too high, with a
gap that drifted over time. Checking against Ember's published methodology
showed the error: Ember uses country-specific lifecycle gas factors and scales
thermal factors down 6% for gross generation data. With those applied, the gap
disappears and the implied factor is flat. The lesson, now built into the
pipeline, is to reproduce a dataset's own method before calling it wrong.

## Other views

![Ghana generation mix](outputs/figures/ghana_generation_mix.png)
![ECOWAS mix 2024](outputs/figures/ecowas_mix_2024.png)

## Checks the pipeline runs

| Check | What it tests | Output |
| --- | --- | --- |
| Coverage | Missing years per country for generation, intensity, demand, net imports | `outputs/check_coverage.csv` |
| Components | Sources sum to total generation (tolerance 0.05 TWh) | `outputs/check_components.csv` |
| Balance | Generation + net imports = demand (tolerance 5%) | `outputs/check_balance.csv` |
| Jumps | Year-on-year changes above 50% on series of at least 0.1 TWh | `outputs/check_jumps.csv` |
| Intensity | Reported intensity vs intensity rebuilt from the fuel mix, and the gas factor each country implies | `outputs/check_intensity.csv`, `outputs/gas_factors_by_country.csv` |
| Drivers | How much each source's change in share moved Ghana's intensity | `outputs/ghana_intensity_drivers.csv` |

The jumps check flags 59 large year-on-year moves. Most are real: Ghana's oil
output fell 72% in 2020 as gas output rose 61%, which is a fuel switch, not an
error. They are listed so each can be explained.

## Run it

```bash
pip install -r requirements.txt
python src/pipeline.py            # uses the cached download if present
python src/pipeline.py --refresh  # re-download the latest data
```

Outputs go to `outputs/`. The notebook `analysis.ipynb` walks through the results.

## Data and assumptions

- **Source:** [Ember, Yearly Electricity Data](https://ember-energy.org/data/yearly-electricity-data/),
  accessed through [Our World in Data's energy dataset](https://github.com/owid/energy-data),
  which republishes Ember's generation, demand, imports and emissions-intensity
  series (with Energy Institute data for some countries).
- **Emission factors:** as described in [Ember's methodology](https://files.ember-energy.org/public-downloads/ember_electricity_data_methodology.pdf):
  IPCC AR5 WG3 Annex III lifecycle midpoints for hydro (24), solar (48),
  bioenergy (230), other renewables (38) and other fossil, including oil (700),
  in gCO2e/kWh, with thermal factors scaled by 0.94 for gross data (the pipeline
  applies this to every country, which matches the reported figures). Wind (11),
  nuclear (12) and coal (820) are approximations of Ember's UNECE-based
  values. Gas factors are not published per country, so the pipeline estimates
  them from the data. All factors are set at the top of `src/pipeline.py`.
- **Scope:** the 15 ECOWAS member states, 2000 to the latest year every country
  reports (2024).

## Next steps

- Load Ember's own CSV directly and compare it with the OWID copy.
- Pull plant-level fuel data from Ghana's Energy Commission to estimate a
  year-by-year gas factor and compare it with Ember's fixed one.
- Add monthly data to see how the fuel mix responds to gas-supply disruptions.

---
Author: Josiah Dzeble. Built with Python (pandas, matplotlib), with help from an AI coding assistant; all results were checked against the source data and Ember's methodology.
