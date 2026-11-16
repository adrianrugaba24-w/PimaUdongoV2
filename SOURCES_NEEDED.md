# Sources needed

Every rule in the hardware path that is not learned from the dataset is listed
here, with where it lives and what is still missing. A row marked `pending` is a
claim the software makes today without a citation behind it; the code says so at
the point of use, the researcher page shows the same word, and nothing in the
farmer card is allowed to rest on a pending rule as if it were settled.

Nothing below is a citation invented to fill a gap. Where the source is not yet
recorded, the row says so.

## 1. pH class boundaries

- **Claim.** Soil reaction is split at pH 5.0, 5.5, 6.0, 6.5, 7.5 and 8.5 into
  very strongly acid, strongly acid, moderately acid, slightly acid, neutral,
  slightly alkaline and strongly alkaline.
- **Where.** `hw_gate.PH_BANDS`, surfaced as `bands.ph` and as "on the acid side"
  / "about neutral" / "on the alkaline side" on the farmer card.
- **Status.** `pending`. The boundary values are the usual class limits; the
  specific source (a soil-science text or a national soil service classification)
  has not been recorded.
- **What is needed.** One citable publication or national classification that
  states these seven classes in water. If the Ghanaian or Ugandan national
  classification differs, that one should win and these numbers should change.

## 2. Electrical-conductivity salinity classes

- **Claim.** A saturated-paste extract is normal below 2 dS/m, slightly saline
  2-4, moderately saline 4-8, strongly saline 8-16, very strongly saline above 16.
- **Where.** `hw_gate.EC_BANDS`.
- **Status.** `pending`, same reason.
- **What is needed.** The salinity-class table being used, with its units stated
  as saturated-paste extract and not as a 1:5 soil-water dilution. The two scales
  differ by roughly a factor of five, so recording the wrong one would move every
  reading by two classes.

## 3. Plausible ranges per field

- **pH 3-10.** The 0-14 scale is definitional. The narrower band, "the range
  agricultural soils occupy", is not yet cited (`hw_schema.FIELDS["ph"].basis`).
- **EC 0-20 dS/m.** 60 dS/m is the physical stop (sea water is about 50). The
  20 dS/m ceiling is the top of typical saturated-paste values, and is not yet
  cited.
- **Moisture 2-75 %.** Stated as: 0 % is an open circuit rather than dry soil, and
  above roughly 75 % the probe is in water rather than soil. This is a probe
  behaviour claim and needs the sensor's own specification, not an agronomy text.
- **Temperature -5 to 55 degC.** -40 to 90 degC are the probe's operating limits;
  the -5 to 55 band is a claim about soil at 0-20 cm in the study region and needs
  a climate or soil-temperature source.
- **What is also true.** These bands were checked against the Ugandan laboratory
  sheet (122 distinct records) for internal consistency only. That sheet is never
  used for training and is not a source for the bounds themselves.

## 4. Reading-quality thresholds

- **Claims.** A value that repeats across 3 consecutive readings (3 for pH and
  moisture, 4 for EC and temperature) is treated as frozen; a step larger than
  25 % moisture, 2 pH units, 5 dS/m or 15 degC within 48 hours is treated as a
  jump; a reading older than 14 days is stale; a calibration older than 365 days
  is stale.
- **Where.** `hw_gate.FLAT_WINDOW`, `FLAT_EPS`, `JUMP_TOL`, `JUMP_HOURS`,
  `STALE_READING_DAYS`, `STALE_CALIBRATION_DAYS`.
- **Status.** `pending`. These are engineering defaults chosen so that a plainly
  broken probe is caught, not values taken from a standard.
- **What is needed.** Either a sensor datasheet or a field protocol that states
  how flat is flat and how fast soil may change. Until then the numbers should be
  read as "a broken probe is caught", not "a healthy probe is certified".

## 5. Crop cycle guidance

- **Claim.** Cowpea and maize are annual crops, so what the soil held before
  sowing matters for them.
- **Where.** `hw_farmer_view.CROPS`.
- **Status.** `recorded`. The annual/perennial classification is taken from the
  crop sheets of the LSACROFT dataset (Mendeley Data, DOI
  10.17632/3wzp9nz3fh.1), which record both crops as sown, harvested and sown
  again within the season.
- **Still needed.** An agronomy source and a perennial example. The guidance is
  independent of any prediction, which is why it can be shown while the forecast
  cannot; a crop this table does not list gets a line saying so rather than a
  guess.

## 6. The laboratory referral line

- **Claim.** "A laboratory soil test is the only way to know what the soil holds.
  Ask your extension officer which laboratory serves your area."
- **Where.** `hw_farmer_view.LABORATORY`, repeated as the next step on every card.
- **Status.** `pending`. The wording is defensible — a probe reads four proxies
  and no laboratory quantity — but the referral route (which officer, which
  laboratory, how long a test takes) is not sourced.
- **What is needed.** A named referral route for the deployment area, checked with
  the Department of Computing and Technology before it is shown to a farmer.

## 7. Sensor-to-unit conversion

- **Claim.** The node's raw EC signal is in dS/m, and its raw pH signal is in pH
  units.
- **Where.** `hw_schema` accepts `ec_dsm` and `ph` as the node sends them;
  `datasets/lsacroft/adapter.py` maps `EC_cal_dS_m` and `pH_raw`.
- **Status.** `pending` for any real probe. The dataset's own conversion is
  recorded in the workbook; the conversion for the probe that will be built is
  not.
- **What is needed.** A per-node calibration record (buffer solutions for pH, a
  standard solution for EC), stored in `readings_store` by
  `POST /api/hw/calibration`. Until a node has one, the gate refuses its readings
  with `no_calibration_record`, which is the intended behaviour rather than a
  bug.

## 8. What is deliberately not sourced, because it is not claimed

- No carbon value, and no carbon band.
- No yield or growth forecast: the model did not beat its baseline.
- No dose, rate, product or volume, in any view, for any role.
- No money figure, on any page, for any role.
- No timing instruction. "Less water than usual" is a position in a spread of
  readings, not a statement that the plot needs water today.

## 9. The SOC track's working numbers

Everything the SOC assessment rests on is a working value carrying
`"source": "pending"` in `backend/scoring_engine.py`. The dashboard prints the
label beside each one.

- **Mukono priors.** `base_soc 2.45 %`, `base_ph 5.80`, `base_ec 0.35 dS/m`. The
  30 m iSDAsoil service answers `401 Jwt is missing` without a key, so none of
  the three could be read from the source the specification names. 2.45 % is
  also 3.4x the median of the measured rows (0.716 %), so the value is carried
  as a prior to be replaced, not as a fact about Mukono.
- **Pillar weights 35 / 35 / 30.** From the specification. No study behind this
  build justifies the split, which is why the weights are printed on the page.
- **Window limits.** Moisture bands, 20-30 degrees C, pH 6.0-7.0, EC 0.2-1.2
  dS/m: working limits from the specification, each marked `pending` for the
  same reason.
- **What is needed.** A key for the iSDAsoil point query, or the Mukono polygons
  exported once and committed, plus a citation for the weights and the windows.
