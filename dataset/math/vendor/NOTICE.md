# Original MATH answer normalizer

`math_equivalence.py` is an unmodified copy of:

https://github.com/hendrycks/math/blob/985bdc1696e88e8643f081a0ff4719da39f2ae2a/modeling/math_equivalence.py

SHA-256: `c4101b1f51a2bb65665194aecd9f761d668c0c248a0350f196c2950e87488527`

Copyright (c) 2021 Dan Hendrycks. Distributed under the adjacent MIT `LICENSE`.

`dataset/math/evaluate.py` wraps this function with local boxed-answer extraction,
input validation, fixed-denominator scoring and aggregate reporting. It does not
change the original normalizer or claim full symbolic equivalence.
