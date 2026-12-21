# Model comparison — XGBoost champion vs points scorecard challenger

Out-of-time validation: weeks ≥ 42 (203,929 applications, bad rate 3.60%); training on earlier weeks (799,828 applications). Both models use the same split.

**Data note.** The local data holds only the first chunk of the static application table, so only 1,003,757 of 1,526,659 applications have those fields; later applications have them 100 % missing. A time split over all applications would validate on cases with no static data and understate every model. The comparison therefore uses only covered applications. The production XGBoost was validated on the uncovered period — its reported Gini should be re-measured after retraining on the full data (recommended in Appendix F).

| Metric | XGBoost (champion) | Scorecard (challenger) | What it means |
|---|---|---|---|
| Gini | 0.581 | 0.453 | Ranking power: 0 = random, 1 = perfect |
| KS | 0.432 | 0.340 | Max separation of goods and bads |
| PSI (train → out-of-time) | 0.062 | 0.204 | Stability: < 0.10 stable, 0.10–0.25 watch, > 0.25 shift |
| Bad rate, safest 10 % | 0.23% | 0.74% | Defaults among the best-scored applications |
| Bad rate, riskiest 10 % | 14.36% | 11.73% | Defaults among the worst-scored applications |
| Mean calibration gap by decile | 0.47% | 1.24% | Average |predicted PD − actual default rate| |
| Features used | 168 | 14 | Fewer = easier to explain and to monitor |

## Calibration by decile (out-of-time)

| Decile | XGBoost predicted | XGBoost actual | Scorecard predicted | Scorecard actual |
|---|---|---|---|---|
| 1 | 0.41% | 0.23% | 0.77% | 0.74% |
| 2 | 0.74% | 0.44% | 1.02% | 1.12% |
| 3 | 1.09% | 0.94% | 1.21% | 1.83% |
| 4 | 1.46% | 1.27% | 1.28% | 1.73% |
| 5 | 1.83% | 1.74% | 1.45% | 2.01% |
| 6 | 2.27% | 2.43% | 1.69% | 2.80% |
| 7 | 2.86% | 3.21% | 1.98% | 3.21% |
| 8 | 3.75% | 4.38% | 2.58% | 4.37% |
| 9 | 5.56% | 6.97% | 3.72% | 6.43% |
| 10 | 13.14% | 14.36% | 7.99% | 11.73% |

## The scorecard

Score = sum of the points of each feature's bin. Scaling: 600 points = good:bad odds 50:1; every **20 points doubles the odds**. Fewer points = higher risk. A feature not provided gets its *missing* bin.

### avgdpdtolclosure24_3658938P — Average DPD (days past due) with tolerance within the past 24 months from the maximum closure date, assuming that the contract is finished. If the contract is ongoing, the calculation is based on the current date.

IV 0.303 · coefficient 0.430 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 388,294 | 1.78% | -0.509 | 48 |
| [1, 3) | 84,795 | 4.15% | +0.363 | 38 |
| [3, +∞) | 64,571 | 8.65% | +1.145 | 28 |
| missing | 262,168 | 2.82% | -0.039 | 42 |

### avgdbddpdlast24m_3658932P — Average days past or before due of payment during the last 24 months.

IV 0.226 · coefficient 0.086 · PSI train → out-of-time 0.001

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -21) | 44,374 | 1.66% | -0.577 | 43 |
| [-21, -13) | 45,224 | 1.59% | -0.620 | 44 |
| [-13, -9) | 46,841 | 1.54% | -0.653 | 44 |
| [-9, -7) | 33,595 | 1.63% | -0.595 | 43 |
| [-7, -5) | 42,353 | 1.78% | -0.505 | 43 |
| [-5, -3) | 53,030 | 2.16% | -0.313 | 43 |
| [-3, -2) | 32,092 | 2.31% | -0.244 | 43 |
| [-2, -1) | 36,213 | 2.73% | -0.069 | 42 |
| [-1, 2) | 79,871 | 3.77% | +0.264 | 41 |
| [2, +∞) | 47,530 | 8.70% | +1.152 | 39 |
| missing | 338,705 | 2.92% | -0.002 | 42 |

### maxdpdlast24m_143P — Maximal days past due in the last 24 months.

IV 0.187 · coefficient 0.102 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 420,958 | 2.44% | -0.187 | 43 |
| [1, 3) | 75,281 | 2.53% | -0.150 | 42 |
| [3, 8) | 61,095 | 3.61% | +0.218 | 41 |
| [8, +∞) | 65,136 | 7.87% | +1.042 | 39 |
| missing | 177,358 | 2.20% | -0.294 | 43 |

### maxdpdtolerance_374P — Maximum number of days past due (with tolerance).

IV 0.176 · coefficient 0.241 · PSI train → out-of-time 0.001

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 2) | 356,333 | 2.29% | -0.253 | 44 |
| [2, 5) | 73,988 | 2.52% | -0.154 | 43 |
| [5, 12) | 66,984 | 3.26% | +0.112 | 41 |
| [12, 33) | 61,928 | 4.42% | +0.429 | 39 |
| [33, +∞) | 63,237 | 7.22% | +0.949 | 35 |
| missing | 177,358 | 2.20% | -0.294 | 44 |

### maxdbddpdtollast6m_4187119P — Maximum number of days past due in last 6 months. This predictor takes the value as a negative number when it represents days before due date.

IV 0.167 · coefficient 0.231 · PSI train → out-of-time 0.031

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -10) | 27,219 | 1.33% | -0.803 | 47 |
| [-10, -3) | 31,464 | 1.51% | -0.677 | 47 |
| [-3, -1) | 24,798 | 1.57% | -0.633 | 46 |
| [-1, 0) | 31,200 | 1.99% | -0.396 | 45 |
| [0, 2) | 118,130 | 2.42% | -0.195 | 43 |
| [2, 5) | 28,975 | 4.39% | +0.422 | 39 |
| [5, +∞) | 33,005 | 9.19% | +1.212 | 34 |
| missing | 505,037 | 2.85% | -0.027 | 42 |

### lastrejectreason_759M — Reason for rejection on the most recent rejected application.

IV 0.167 · coefficient 0.433 · PSI train → out-of-time 0.063

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| P198_131_9 | 23,158 | 3.09% | +0.058 | 41 |
| P45_84_106 | 26,894 | 8.30% | +1.100 | 28 |
| P94_109_143 | 108,865 | 4.30% | +0.399 | 37 |
| P99_56_166 | 111,836 | 3.86% | +0.287 | 38 |
| a55475b1 | 521,981 | 2.15% | -0.317 | 46 |
| other | 7,094 | 3.48% | +0.182 | 40 |

### lastst_736L — Status of the client's previous credit application.

IV 0.141 · coefficient 0.289 · PSI train → out-of-time 0.003

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| A | 193,570 | 2.51% | -0.158 | 43 |
| D | 194,706 | 4.76% | +0.505 | 38 |
| K | 167,361 | 1.97% | -0.403 | 45 |
| T | 56,284 | 2.54% | -0.144 | 43 |
| missing | 176,359 | 2.20% | -0.290 | 44 |
| other | 11,548 | 5.71% | +0.698 | 36 |

### numinstpaidearly3d_3546850L — Number of instalments paid more than three days before the due date.

IV 0.133 · coefficient 0.626 · PSI train → out-of-time 0.001

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 36,832 | 6.13% | +0.773 | 28 |
| [1, 3) | 56,627 | 4.96% | +0.548 | 32 |
| [3, 5) | 52,415 | 3.85% | +0.286 | 37 |
| [5, 8) | 69,936 | 3.22% | +0.101 | 40 |
| [8, 11) | 52,904 | 2.80% | -0.044 | 43 |
| [11, 15) | 58,462 | 2.40% | -0.201 | 46 |
| [15, 20) | 49,063 | 2.21% | -0.287 | 47 |
| [20, 29) | 57,515 | 2.10% | -0.339 | 48 |
| [29, 47) | 57,231 | 1.91% | -0.437 | 50 |
| [47, +∞) | 55,938 | 1.32% | -0.809 | 57 |
| missing | 252,905 | 2.79% | -0.050 | 43 |

### lastdelinqdate_224D — Date of the last delinquency occurrence.

IV 0.130 · coefficient 0.179 · PSI train → out-of-time 0.004

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -1,354) | 26,579 | 4.77% | +0.509 | 39 |
| [-1,354, -922) | 26,556 | 2.85% | -0.026 | 42 |
| [-922, -635) | 26,605 | 2.80% | -0.046 | 42 |
| [-635, -443) | 26,615 | 3.14% | +0.075 | 42 |
| [-443, -295) | 26,557 | 3.21% | +0.097 | 42 |
| [-295, -184) | 26,599 | 3.57% | +0.206 | 41 |
| [-184, -100) | 26,647 | 3.71% | +0.247 | 41 |
| [-100, -44) | 26,632 | 4.64% | +0.481 | 40 |
| [-44, -11) | 25,729 | 6.14% | +0.776 | 38 |
| [-11, +∞) | 27,519 | 6.76% | +0.879 | 37 |
| missing | 533,790 | 2.31% | -0.243 | 43 |

### avgdbddpdlast3m_4187120P — Average days past or before due of payment during the last 3 months.

IV 0.120 · coefficient 0.067 · PSI train → out-of-time 0.022

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -25) | 25,202 | 1.80% | -0.495 | 43 |
| [-25, -13) | 27,218 | 1.72% | -0.545 | 43 |
| [-13, -9) | 21,051 | 1.77% | -0.512 | 43 |
| [-9, -6) | 25,342 | 1.96% | -0.411 | 43 |
| [-6, -4) | 22,125 | 1.92% | -0.432 | 43 |
| [-4, -2) | 32,171 | 2.19% | -0.299 | 43 |
| [-2, -1) | 22,526 | 2.62% | -0.111 | 42 |
| [-1, 0) | 28,318 | 2.74% | -0.067 | 42 |
| [0, 1) | 26,825 | 4.18% | +0.369 | 41 |
| [1, +∞) | 33,716 | 8.09% | +1.071 | 40 |
| missing | 535,334 | 2.85% | -0.026 | 42 |

### numrejects9m_859L — Number of credit applications that were rejected in the last 9 months.

IV 0.110 · coefficient 0.152 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 661,298 | 2.45% | -0.184 | 43 |
| [1, +∞) | 138,530 | 5.21% | +0.601 | 39 |

### days90_310L — Number of credit bureau queries for the last 90 days.

IV 0.105 · coefficient 0.756 · PSI train → out-of-time 0.102

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 297,229 | 2.16% | -0.312 | 49 |
| [1, 2) | 169,249 | 2.49% | -0.164 | 46 |
| [2, 4) | 150,637 | 3.29% | +0.121 | 39 |
| [4, +∞) | 73,341 | 5.74% | +0.703 | 27 |
| missing | 109,372 | 3.29% | +0.120 | 39 |

### pmtssum_45A — Sum of tax deductions for the client.

IV 0.103 · coefficient 0.916 · PSI train → out-of-time 9.004

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1,685) | 114,526 | 4.52% | +0.451 | 30 |
| [1,685, 4,250) | 55,588 | 4.05% | +0.338 | 33 |
| [4,250, 6,032) | 58,941 | 3.10% | +0.059 | 40 |
| [6,032, 8,392) | 57,264 | 3.27% | +0.114 | 39 |
| [8,392, 11,313) | 57,262 | 3.12% | +0.066 | 40 |
| [11,313, 14,828) | 57,263 | 2.97% | +0.015 | 42 |
| [14,828, 19,607) | 57,266 | 2.70% | -0.080 | 44 |
| [19,607, 28,726) | 57,264 | 2.02% | -0.381 | 52 |
| [28,726, +∞) | 57,264 | 1.30% | -0.828 | 64 |
| missing | 227,190 | 2.35% | -0.224 | 48 |

### maxdbddpdlast1m_3658939P — Maximum number of days past due in the last month. A negative value indicates the number of days before the due date.

IV 0.100 · coefficient 0.137 · PSI train → out-of-time 0.004

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -22) | 28,948 | 1.82% | -0.485 | 44 |
| [-22, -11) | 27,578 | 1.66% | -0.576 | 44 |
| [-11, -6) | 30,321 | 1.80% | -0.494 | 44 |
| [-6, -4) | 18,031 | 1.83% | -0.479 | 44 |
| [-4, -2) | 28,826 | 1.98% | -0.397 | 44 |
| [-2, -1) | 20,112 | 2.21% | -0.288 | 43 |
| [-1, 0) | 33,828 | 2.71% | -0.079 | 42 |
| [0, 2) | 70,138 | 3.47% | +0.177 | 41 |
| [2, +∞) | 33,824 | 7.32% | +0.964 | 38 |
| missing | 508,222 | 2.89% | -0.012 | 42 |
