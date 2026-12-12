# Upload note — pumpfun-sprint-6

- Bounty: Pump.fun 6h Paper Sprint: Sharpest Trading Bot Wins
  (`u-hamsyh-pump-fun-6h-paper-sprint-sharpest-cfe357b3`), $2, gratis,
  entries close 14 Des 2026 11:30 WIB.
- Entrypoint: `main.py` (Python 3.13) + `vendor/makefun_bot.py`
  (shim resmi make.fun dari kit pumpfun-replay/v2 yang sudah ada lokal,
  disalin apa adanya).
- Strategi: mean-reversion dip-buy pada token yang sudah terbukti likuid
  (umur/volume/reserve/buyer minimum), TP +14% / target EMA, trailing
  stop, SL -9%, time stop, rem drawdown, pacing kuota 20 mint bertingkat.
- README badge mengasumsikan repo `galih90/pumpfun-sprint-6`; sesuaikan
  bila nama repo GitHub berbeda.
- Belum dibuatkan repo GitHub dan belum submit (sesuai instruksi builder).
