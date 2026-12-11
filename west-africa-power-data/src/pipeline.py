"""West Africa power-sector data pipeline.

Downloads Ember's yearly electricity data (as republished in Our World in Data's
energy dataset), keeps the 15 ECOWAS countries, runs data-quality checks, and
writes tidy data, check results and charts to ../outputs/.

Run from the repository root:
    python src/pipeline.py
"""

from __future__ import annotations

import sys
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
OUT_DIR = ROOT / "outputs"
FIG_DIR = OUT_DIR / "figures"

SOURCE_URL = "https://raw.githubusercontent.com/owid/energy-data/master/owid-energy-data.csv"
RAW_FILE = DATA_DIR / "owid-energy-data.csv"

ECOWAS = [
    "Benin", "Burkina Faso", "Cape Verde", "Cote d'Ivoire", "Gambia", "Ghana",
    "Guinea", "Guinea-Bissau", "Liberia", "Mali", "Niger", "Nigeria",
    "Senegal", "Sierra Leone", "Togo",
]
FOCUS = "Ghana"
START_YEAR = 2000

# Generation by source, TWh. These components should add up to the total.
SOURCES = {
    "coal_electricity": "Coal",
    "gas_electricity": "Gas",
    "oil_electricity": "Oil",
    "nuclear_electricity": "Nuclear",
    "hydro_electricity": "Hydro",
    "solar_electricity": "Solar",
    "wind_electricity": "Wind",
    "biofuel_electricity": "Bioenergy",
    "other_renewable_exc_biofuel_electricity": "Other renewables",
}
TOTAL = "electricity_generation"
DEMAND = "electricity_demand"
NET_IMPORTS = "net_elec_imports"
INTENSITY = "carbon_intensity_elec"

# Lifecycle emission factors, gCO2e/kWh of net generation, as set out in
# Ember's electricity data methodology: IPCC AR5 WG3 Annex III midpoints for
# hydro, solar, bioenergy, other renewables and "other fossil" (oil), and
# UNECE values for wind and nuclear (approximate here). Gas uses a
# country-specific lifecycle factor (Jordaan et al. 2022) that is not
# published per country, so the pipeline estimates it from the data.
EMISSION_FACTORS = {
    "coal_electricity": 820,
    "oil_electricity": 700,
    "nuclear_electricity": 12,
    "hydro_electricity": 24,
    "solar_electricity": 48,
    "wind_electricity": 11,
    "biofuel_electricity": 230,
    "other_renewable_exc_biofuel_electricity": 38,
}
IPCC_GAS_MEDIAN = 490
# Ember scales thermal factors down 6% where generation is reported gross.
THERMAL_GROSS_ADJUSTMENT = 0.94
THERMAL = {"coal_electricity", "oil_electricity"}
MIN_GAS_TWH = 0.5           # estimate a gas factor only where gas output is material

SUM_TOLERANCE_TWH = 0.05   # rounding allowance when components are summed
BALANCE_TOLERANCE = 0.05   # 5% gap allowed between supply and demand
JUMP_THRESHOLD = 0.5       # flag year-on-year changes above 50%


def download(force: bool = False) -> Path:
    """Download the raw CSV once and cache it in data/."""
    DATA_DIR.mkdir(exist_ok=True)
    if RAW_FILE.exists() and not force:
        return RAW_FILE
    import urllib.request

    print(f"Downloading {SOURCE_URL} ...")
    urllib.request.urlretrieve(SOURCE_URL, RAW_FILE)
    return RAW_FILE


def load(path: Path) -> pd.DataFrame:
    cols = ["country", "year", TOTAL, DEMAND, NET_IMPORTS, INTENSITY, *SOURCES]
    df = pd.read_csv(path, usecols=cols)
    df = df[df["country"].isin(ECOWAS) & (df["year"] >= START_YEAR)]
    missing = sorted(set(ECOWAS) - set(df["country"]))
    if missing:
        sys.exit(f"Countries missing from source: {missing}")
    return df.sort_values(["country", "year"]).reset_index(drop=True)


def tidy(df: pd.DataFrame) -> pd.DataFrame:
    """Long format: one row per country, year and source."""
    long = df.melt(
        id_vars=["country", "year"], value_vars=list(SOURCES),
        var_name="source", value_name="generation_twh",
    )
    long["source"] = long["source"].map(SOURCES)
    return long.dropna(subset=["generation_twh"])


# ---------------------------------------------------------------- checks
def check_coverage(df: pd.DataFrame) -> pd.DataFrame:
    """Count missing years per country for the key series."""
    last_year = int(df[df[TOTAL].notna()].groupby("country")["year"].max().min())
    years = range(START_YEAR, last_year + 1)
    rows = []
    for country, g in df.groupby("country"):
        g = g.set_index("year").reindex(years)
        for col in [TOTAL, INTENSITY, DEMAND, NET_IMPORTS]:
            gaps = [y for y in years if pd.isna(g.loc[y, col])]
            rows.append({"country": country, "series": col,
                         "years_missing": len(gaps),
                         "missing": ", ".join(map(str, gaps[:10]))})
    return pd.DataFrame(rows)


def check_components(df: pd.DataFrame) -> pd.DataFrame:
    """Do the sources add up to total generation?"""
    out = df[["country", "year", TOTAL]].copy()
    out["sum_of_sources"] = df[list(SOURCES)].sum(axis=1, min_count=1)
    out["gap_twh"] = (out[TOTAL] - out["sum_of_sources"]).round(3)
    out["flag"] = out["gap_twh"].abs() > SUM_TOLERANCE_TWH
    return out


def check_balance(df: pd.DataFrame) -> pd.DataFrame:
    """Generation + net imports should be close to demand."""
    out = df[["country", "year", TOTAL, NET_IMPORTS, DEMAND]].copy()
    out["supply_twh"] = out[TOTAL] + out[NET_IMPORTS]
    out["gap_pct"] = ((out["supply_twh"] - out[DEMAND]) / out[DEMAND] * 100).round(1)
    out["flag"] = out["gap_pct"].abs() > BALANCE_TOLERANCE * 100
    return out


def check_jumps(df: pd.DataFrame) -> pd.DataFrame:
    """Flag year-on-year changes large enough to deserve a second look."""
    rows = []
    for country, g in df.groupby("country"):
        g = g.set_index("year")
        for col in [TOTAL, *SOURCES]:
            s = g[col]
            prev = s.shift(1)
            change = (s - prev) / prev
            big = change[(prev >= 0.1) & (change.abs() > JUMP_THRESHOLD)]
            for year, pct in big.items():
                rows.append({"country": country, "series": SOURCES.get(col, "Total"),
                             "year": year, "from_twh": prev[year], "to_twh": s[year],
                             "change_pct": round(pct * 100, 1)})
    return pd.DataFrame(rows)


def non_gas_emissions(df: pd.DataFrame) -> pd.Series:
    """Emissions from every source except gas, in (TWh x g/kWh)."""
    total = 0
    for col, factor in EMISSION_FACTORS.items():
        if col in THERMAL:
            factor *= THERMAL_GROSS_ADJUSTMENT
        total = total + df[col].fillna(0) * factor
    return total


def check_intensity(df: pd.DataFrame) -> pd.DataFrame:
    """Rebuild Ember's reported emissions intensity from the fuel mix.

    Step 1: for each country-year, solve for the gas emission factor that
    reproduces the reported intensity, holding other sources at Ember's
    published factors. Step 2: if Ember uses one fixed factor per country,
    those estimates should be flat over time; take the median as the
    country's factor. Step 3: rebuild intensity with it and measure the error.
    """
    out = df[["country", "year", TOTAL, INTENSITY, "gas_electricity", "oil_electricity"]].copy()
    other = non_gas_emissions(df)
    gas = df["gas_electricity"].fillna(0)
    out["gas_factor_needed"] = ((df[INTENSITY] * df[TOTAL] - other) / gas).where(gas >= MIN_GAS_TWH).round(0)
    country_factor = out.groupby("country")["gas_factor_needed"].median()
    out["gas_factor_used"] = out["country"].map(country_factor).fillna(IPCC_GAS_MEDIAN)
    out["rebuilt_intensity"] = ((other + gas * out["gas_factor_used"]) / df[TOTAL]).round(1)
    out["error_g_per_kwh"] = (out[INTENSITY] - out["rebuilt_intensity"]).round(1)
    out["error_pct"] = (out["error_g_per_kwh"] / out[INTENSITY] * 100).round(1)
    return out


def gas_factor_summary(intensity: pd.DataFrame) -> pd.DataFrame:
    """One row per country with material gas generation."""
    g = intensity.dropna(subset=["gas_factor_needed"]).groupby("country")["gas_factor_needed"]
    return pd.DataFrame({
        "gas_factor_median": g.median(), "min": g.min(), "max": g.max(),
        "years": g.count(),
    }).sort_values("gas_factor_median", ascending=False)


def intensity_drivers(df: pd.DataFrame, intensity: pd.DataFrame, country: str,
                      start: int, end: int) -> pd.DataFrame:
    """How much of the change in intensity comes from the shift in fuel shares?
    Shares x factors, compared between two years."""
    g = df[df["country"] == country].set_index("year")
    gas_f = intensity.loc[intensity["country"] == country, "gas_factor_used"].iloc[0]
    factors = {c: f * (THERMAL_GROSS_ADJUSTMENT if c in THERMAL else 1) for c, f in EMISSION_FACTORS.items()}
    factors["gas_electricity"] = gas_f
    rows = []
    for col, f in factors.items():
        s0 = (g.loc[start, col] or 0) / g.loc[start, TOTAL] if pd.notna(g.loc[start, col]) else 0
        s1 = (g.loc[end, col] or 0) / g.loc[end, TOTAL] if pd.notna(g.loc[end, col]) else 0
        contrib = (s1 - s0) * f
        if abs(contrib) >= 0.5:
            rows.append({"source": SOURCES[col], f"share_{start}_pct": round(s0 * 100, 1),
                         f"share_{end}_pct": round(s1 * 100, 1), "factor_g_per_kwh": round(f),
                         "contribution_g_per_kwh": round(contrib, 1)})
    return pd.DataFrame(rows).sort_values("contribution_g_per_kwh", ascending=False)


# ---------------------------------------------------------------- charts
COLORS = {
    "Gas": "#d98c3c", "Oil": "#7a4a2b", "Coal": "#3d3d3d", "Hydro": "#3a7cc2",
    "Solar": "#f2c230", "Wind": "#79b8d9", "Bioenergy": "#6aa84f",
    "Nuclear": "#9b6bb5", "Other renewables": "#2f9e8f",
}


def chart_mix(long: pd.DataFrame, country: str) -> Path:
    g = long[long["country"] == country].pivot_table(
        index="year", columns="source", values="generation_twh", aggfunc="sum")
    g = g.loc[:, g.sum() > 0.05]
    order = [s for s in COLORS if s in g.columns]
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.stackplot(g.index, [g[s] for s in order], labels=order,
                 colors=[COLORS[s] for s in order], alpha=0.9)
    ax.set_title(f"{country}: electricity generation by source")
    ax.set_ylabel("TWh")
    ax.legend(loc="upper left", frameon=False)
    ax.spines[["top", "right"]].set_visible(False)
    path = FIG_DIR / f"{country.lower().replace(' ', '_')}_generation_mix.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def chart_intensity(intensity: pd.DataFrame, country: str) -> Path:
    g = intensity[intensity["country"] == country].set_index("year")
    fig, ax = plt.subplots(figsize=(9, 5))
    ax.plot(g.index, g[INTENSITY], label="Reported by Ember", color="#c0392b", lw=3, alpha=0.6)
    ax.plot(g.index, g["rebuilt_intensity"], label="Rebuilt from fuel mix (this pipeline)",
            color="#222", lw=1.5, ls="--")
    ax.set_title(f"{country}: emissions intensity of electricity, reported vs rebuilt")
    ax.set_ylabel("gCO2e per kWh")
    ax.set_ylim(bottom=0)
    ax.legend(frameon=False, loc="upper left")
    ax.spines[["top", "right"]].set_visible(False)
    path = FIG_DIR / f"{country.lower().replace(' ', '_')}_intensity_check.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def chart_region(df: pd.DataFrame, year: int) -> Path:
    g = df[df["year"] == year].set_index("country")
    shares = g[list(SOURCES)].div(g[TOTAL], axis=0).rename(columns=SOURCES) * 100
    shares = shares.loc[:, shares.sum() > 0.5]
    shares = shares.loc[g[TOTAL].sort_values().index]
    order = [s for s in COLORS if s in shares.columns]
    fig, ax = plt.subplots(figsize=(9, 6))
    left = pd.Series(0.0, index=shares.index)
    for s in order:
        ax.barh(shares.index, shares[s], left=left, color=COLORS[s], label=s)
        left += shares[s].fillna(0)
    for i, (c, v) in enumerate(g.loc[shares.index, TOTAL].items()):
        ax.text(101, i, f"{v:.1f} TWh", va="center", fontsize=8)
    ax.set_xlim(0, 115)
    ax.set_xlabel(f"Share of generation, {year} (%)")
    ax.set_title(f"ECOWAS: electricity mix by country, {year} (sorted by total generation)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, -0.22), ncol=len(order), frameon=False, fontsize=8)
    ax.spines[["top", "right"]].set_visible(False)
    path = FIG_DIR / f"ecowas_mix_{year}.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


def chart_gas_factor(intensity: pd.DataFrame) -> Path:
    """Gas factor each country-year implies: flat lines = one fixed factor."""
    fig, ax = plt.subplots(figsize=(9, 5))
    palette = ["#c0392b", "#2c7fb8", "#7f7f7f", "#e69f00", "#6aa84f"]
    summary = gas_factor_summary(intensity)
    for c, color in zip(summary.index, palette):
        g = intensity[intensity["country"] == c].dropna(subset=["gas_factor_needed"])
        ax.plot(g["year"], g["gas_factor_needed"], label=f"{c} ({summary.loc[c, 'gas_factor_median']:.0f})",
                color=color, lw=2, marker="o", ms=3)
    ax.axhline(IPCC_GAS_MEDIAN, color="#333", ls=":", lw=1.5)
    ax.text(2000.2, IPCC_GAS_MEDIAN + 6, f"IPCC global median for gas ({IPCC_GAS_MEDIAN})", fontsize=8, color="#333")
    ax.set_ylim(450, 760)
    ax.set_title("Gas emission factor implied by Ember's reported intensity")
    ax.set_ylabel("gCO2e per kWh of gas generation")
    ax.legend(frameon=False, ncol=3, loc="upper left", fontsize=9)
    ax.spines[["top", "right"]].set_visible(False)
    path = FIG_DIR / "gas_factor_needed.png"
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    return path


# ---------------------------------------------------------------- main
def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    FIG_DIR.mkdir(exist_ok=True)
    df = load(download(force="--refresh" in sys.argv))
    # Latest year that every country reports (some countries publish earlier).
    last_year = int(df[df[TOTAL].notna()].groupby("country")["year"].max().min())
    long = tidy(df)
    long.to_csv(OUT_DIR / "ecowas_generation_long.csv", index=False)

    checks = {
        "coverage": check_coverage(df),
        "components": check_components(df),
        "balance": check_balance(df),
        "jumps": check_jumps(df),
        "intensity": check_intensity(df),
    }
    for name, table in checks.items():
        table.to_csv(OUT_DIR / f"check_{name}.csv", index=False)

    summary = gas_factor_summary(checks["intensity"])
    summary.to_csv(OUT_DIR / "gas_factors_by_country.csv")
    drivers = intensity_drivers(df, checks["intensity"], FOCUS, START_YEAR, last_year)
    drivers.to_csv(OUT_DIR / f"{FOCUS.lower()}_intensity_drivers.csv", index=False)

    chart_mix(long, FOCUS)
    chart_intensity(checks["intensity"], FOCUS)
    chart_region(df, last_year)
    chart_gas_factor(checks["intensity"])

    comp, bal, jumps, inten = (checks[k] for k in ["components", "balance", "jumps", "intensity"])
    within = inten.dropna(subset=["error_pct"])
    print(f"Rows: {len(df)} country-years, {START_YEAR}-{last_year}")
    print(f"Component sums off by > {SUM_TOLERANCE_TWH} TWh: {int(comp['flag'].sum())} rows")
    print(f"Supply vs demand gap > {BALANCE_TOLERANCE:.0%}: {int(bal['flag'].sum())} rows")
    print(f"Year-on-year jumps > {JUMP_THRESHOLD:.0%}: {len(jumps)}")
    w = within[TOTAL]
    ok2 = within["error_pct"].abs() <= 2
    print(f"Intensity rebuilt within 2%: {ok2.mean():.0%} of {len(within)} country-years, "
          f"covering {w[ok2].sum() / w.sum():.1%} of all generation")
    small = within[TOTAL] < 0.5
    print(f"Median error, systems >= 0.5 TWh: {within.loc[~small, 'error_pct'].abs().median():.1f}%; "
          f"systems < 0.5 TWh: {within.loc[small, 'error_pct'].abs().median():.1f}% (rounding in the source)")
    print("Implied gas factors (g/kWh):")
    print(summary.to_string())
    print(f"{FOCUS} intensity drivers {START_YEAR}-{last_year}:")
    print(drivers.to_string(index=False))
    print(f"Outputs written to {OUT_DIR}")


if __name__ == "__main__":
    main()
