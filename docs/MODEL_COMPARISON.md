# Model comparison — XGBoost champion vs points scorecard challenger

> **Context:** model validation of 21 December 2026. The XGBoost model and the scorecard have not been retrained since, so these figures still describe the models used by policy `retail-2.5`; policy changes after that date did not touch the models.

Out-of-time validation: weeks ≥ 42 (203,929 applications, bad rate 3.60%); training on earlier weeks (799,828 applications). Both models use the same split.

**Data note.** The local data holds only the first chunk of the static application table, so only 1,003,757 of 1,526,659 applications have those fields; later applications have them 100 % missing. A time split over all applications would validate on cases with no static data and understate every model. The comparison therefore uses only covered applications. The production XGBoost was validated on the uncovered period — its reported Gini should be re-measured after retraining on the full data (recommended in Appendix F).

| Metric | XGBoost (champion) | Scorecard (challenger) | What it means |
|---|---|---|---|
| Gini | 0.581 | 0.472 | Ranking power: 0 = random, 1 = perfect |
| KS | 0.432 | 0.353 | Max separation of goods and bads |
| PSI (train → out-of-time) | 0.062 | 0.009 | Stability: < 0.10 stable, 0.10–0.25 watch, > 0.25 shift |
| Bad rate, safest 10 % | 0.23% | 0.76% | Defaults among the best-scored applications |
| Bad rate, riskiest 10 % | 14.36% | 11.77% | Defaults among the worst-scored applications |
| Mean calibration gap by decile | 0.47% | 0.75% | Average |predicted PD − actual default rate| |
| Features used | 168 | 14 | Fewer = easier to explain and to monitor |

## Calibration by decile (out-of-time)

| Decile | XGBoost predicted | XGBoost actual | Scorecard predicted | Scorecard actual |
|---|---|---|---|---|
| 1 | 0.41% | 0.23% | 0.61% | 0.76% |
| 2 | 0.74% | 0.44% | 0.96% | 0.98% |
| 3 | 1.09% | 0.94% | 1.27% | 1.39% |
| 4 | 1.46% | 1.27% | 1.55% | 1.67% |
| 5 | 1.83% | 1.74% | 1.80% | 2.30% |
| 6 | 2.27% | 2.43% | 2.16% | 2.59% |
| 7 | 2.86% | 3.21% | 2.50% | 3.36% |
| 8 | 3.75% | 4.38% | 3.16% | 4.36% |
| 9 | 5.56% | 6.97% | 4.57% | 6.80% |
| 10 | 13.14% | 14.36% | 9.88% | 11.77% |

## The scorecard

Score = sum of the points of each feature's bin. Scaling: 600 points = good:bad odds 50:1; every **20 points doubles the odds**. Fewer points = higher risk. A feature not provided gets its *missing* bin.

### avgdpdtolclosure24_3658938P — Average DPD (days past due) with tolerance within the past 24 months from the maximum closure date, assuming that the contract is finished. If the contract is ongoing, the calculation is based on the current date.

IV 0.303 · coefficient 0.413 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 388,294 | 1.78% | -0.509 | 48 |
| [1, 3) | 84,795 | 4.15% | +0.363 | 38 |
| [3, +∞) | 64,571 | 8.65% | +1.145 | 28 |
| missing | 262,168 | 2.82% | -0.039 | 42 |

### avgdbddpdlast24m_3658932P — Average days past or before due of payment during the last 24 months.

IV 0.226 · coefficient 0.125 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -7) | 170,034 | 1.61% | -0.613 | 44 |
| [-7, -5) | 42,353 | 1.78% | -0.505 | 44 |
| [-5, -2) | 85,122 | 2.21% | -0.287 | 43 |
| [-2, -1) | 36,213 | 2.73% | -0.069 | 42 |
| [-1, 2) | 79,871 | 3.77% | +0.264 | 41 |
| [2, +∞) | 47,530 | 8.70% | +1.152 | 38 |
| missing | 338,705 | 2.92% | -0.002 | 42 |

### maxdpdlast24m_143P — Maximal days past due in the last 24 months.

IV 0.187 · coefficient 0.113 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 420,958 | 2.44% | -0.187 | 43 |
| [1, 3) | 75,281 | 2.53% | -0.150 | 42 |
| [3, 8) | 61,095 | 3.61% | +0.218 | 41 |
| [8, +∞) | 65,136 | 7.87% | +1.042 | 39 |
| missing | 177,358 | 2.20% | -0.294 | 43 |

### maxdpdtolerance_374P — Maximum number of days past due (with tolerance).

IV 0.176 · coefficient 0.211 · PSI train → out-of-time 0.001

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 2) | 356,333 | 2.29% | -0.253 | 44 |
| [2, 5) | 73,988 | 2.52% | -0.154 | 43 |
| [5, 12) | 66,984 | 3.26% | +0.112 | 41 |
| [12, 33) | 61,928 | 4.42% | +0.429 | 39 |
| [33, +∞) | 63,237 | 7.22% | +0.949 | 36 |
| missing | 177,358 | 2.20% | -0.294 | 44 |

### maxdbddpdtollast6m_4187119P — Maximum number of days past due in last 6 months. This predictor takes the value as a negative number when it represents days before due date.

IV 0.167 · coefficient 0.232 · PSI train → out-of-time 0.031

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -10) | 27,219 | 1.33% | -0.803 | 47 |
| [-10, -1) | 56,262 | 1.54% | -0.658 | 46 |
| [-1, 0) | 31,200 | 1.99% | -0.396 | 45 |
| [0, 2) | 118,130 | 2.42% | -0.195 | 43 |
| [2, 5) | 28,975 | 4.39% | +0.422 | 39 |
| [5, +∞) | 33,005 | 9.19% | +1.212 | 34 |
| missing | 505,037 | 2.85% | -0.027 | 42 |

### lastrejectdate_50D — Date of most recent rejected application by the applicant.

IV 0.162 · coefficient 0.598 · PSI train → out-of-time 0.002

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -2,209) | 37,591 | 1.97% | -0.405 | 49 |
| [-2,209, -974) | 75,137 | 2.91% | -0.006 | 42 |
| [-974, -297) | 112,632 | 3.56% | +0.204 | 38 |
| [-297, -190) | 37,672 | 4.09% | +0.348 | 36 |
| [-190, -29) | 74,908 | 5.10% | +0.578 | 32 |
| [-29, +∞) | 38,039 | 6.21% | +0.788 | 28 |
| missing | 423,849 | 2.06% | -0.359 | 48 |

### numinstpaidearly3d_3546850L — Number of instalments paid more than three days before the due date.

IV 0.131 · coefficient 0.420 · PSI train → out-of-time 0.001

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 36,832 | 6.13% | +0.773 | 33 |
| [1, 3) | 56,627 | 4.96% | +0.548 | 35 |
| [3, 5) | 52,415 | 3.85% | +0.286 | 39 |
| [5, 11) | 122,840 | 3.04% | +0.041 | 42 |
| [11, 47) | 222,271 | 2.16% | -0.313 | 46 |
| [47, +∞) | 55,938 | 1.32% | -0.809 | 52 |
| missing | 252,905 | 2.79% | -0.050 | 43 |

### maxdpdlast6m_474P — Maximum days past due in the last 6 months.

IV 0.127 · coefficient 0.055 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 2) | 546,685 | 2.65% | -0.101 | 42 |
| [2, +∞) | 75,785 | 6.59% | +0.851 | 41 |
| missing | 177,358 | 2.20% | -0.294 | 42 |

### avgdbddpdlast3m_4187120P — Average days past or before due of payment during the last 3 months.

IV 0.120 · coefficient 0.111 · PSI train → out-of-time 0.021

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -9) | 73,471 | 1.76% | -0.519 | 44 |
| [-9, -4) | 47,467 | 1.94% | -0.421 | 43 |
| [-4, -2) | 32,171 | 2.19% | -0.299 | 43 |
| [-2, 0) | 50,844 | 2.69% | -0.086 | 42 |
| [0, 1) | 26,825 | 4.18% | +0.369 | 41 |
| [1, +∞) | 33,716 | 8.09% | +1.071 | 39 |
| missing | 535,334 | 2.85% | -0.026 | 42 |

### days90_310L — Number of credit bureau queries for the last 90 days.

IV 0.105 · coefficient 0.561 · PSI train → out-of-time 0.102

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 1) | 297,229 | 2.16% | -0.312 | 47 |
| [1, 2) | 169,249 | 2.49% | -0.164 | 45 |
| [2, 4) | 150,637 | 3.29% | +0.121 | 40 |
| [4, +∞) | 73,341 | 5.74% | +0.703 | 31 |
| missing | 109,372 | 3.29% | +0.120 | 40 |

### maxdbddpdlast1m_3658939P — Maximum number of days past due in the last month. A negative value indicates the number of days before the due date.

IV 0.100 · coefficient 0.185 · PSI train → out-of-time 0.004

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -4) | 104,878 | 1.78% | -0.510 | 45 |
| [-4, -2) | 28,826 | 1.98% | -0.397 | 44 |
| [-2, -1) | 20,112 | 2.21% | -0.288 | 44 |
| [-1, 0) | 33,828 | 2.71% | -0.079 | 42 |
| [0, 2) | 70,138 | 3.47% | +0.177 | 41 |
| [2, +∞) | 33,824 | 7.32% | +0.964 | 37 |
| missing | 508,222 | 2.89% | -0.012 | 42 |

### mobilephncnt_593L — Number of persons with the same mobile phone number.

IV 0.092 · coefficient 0.697 · PSI train → out-of-time 0.000

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, 2) | 449,931 | 2.22% | -0.283 | 48 |
| [2, 3) | 210,652 | 3.33% | +0.135 | 39 |
| [3, +∞) | 139,245 | 4.58% | +0.466 | 33 |

### firstclxcampaign_1125D — Date of the client's first campaign.

IV 0.091 · coefficient 0.719 · PSI train → out-of-time 0.147

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -1,181) | 103,998 | 1.55% | -0.649 | 55 |
| [-1,181, -1,056) | 69,900 | 1.63% | -0.600 | 54 |
| [-1,056, -857) | 34,832 | 2.20% | -0.292 | 48 |
| [-857, -553) | 69,700 | 2.67% | -0.094 | 44 |
| [-553, -126) | 34,740 | 3.58% | +0.208 | 38 |
| [-126, +∞) | 34,914 | 3.85% | +0.284 | 36 |
| missing | 451,744 | 3.42% | +0.160 | 39 |

### dateofbirth_337D — Client's date of birth.

IV 0.089 · coefficient 0.908 · PSI train → out-of-time 0.095

| Bin | Applications | Bad rate | WoE | Points |
|---|---|---|---|---|
| [−∞, -21,144) | 138,089 | 1.64% | -0.590 | 57 |
| [-21,144, -18,889) | 69,048 | 2.34% | -0.227 | 48 |
| [-18,889, -16,972) | 69,011 | 2.63% | -0.111 | 45 |
| [-16,972, -11,178) | 276,188 | 2.98% | +0.019 | 42 |
| [-11,178, -9,769) | 69,060 | 3.69% | +0.241 | 36 |
| [-9,769, +∞) | 69,060 | 4.82% | +0.519 | 28 |
| missing | 109,372 | 3.29% | +0.120 | 39 |
