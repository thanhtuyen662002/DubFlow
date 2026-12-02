# PP-OCRv4 mobile text recogniser (Chinese)

DubFlow uses this text-recognition model to read the text the detector found
(`ppocrv4-det.md`), so a crop window or a finished film can be checked for
burned-in captions, credits, disclaimers and labels before anyone sees it
(ADR-0062). It reads Chinese characters, Latin letters and digits.

- Model: `ch_PP-OCRv4_rec_infer.onnx`, PaddleOCR PP-OCRv4 mobile recognition
  (SVTR-LCNet with CTC), as converted to ONNX and published by the RapidOCR
  project (<https://huggingface.co/SWHL/RapidOCR>, file
  `PP-OCRv4/ch_PP-OCRv4_rec_infer.onnx`, revision
  `1cfba2e90fc938db55889873735088de210cc173`). Its character list is read from
  the model's own metadata.
- Original model: PaddlePaddle/PaddleOCR (<https://github.com/PaddlePaddle/PaddleOCR>).
- License: Apache License 2.0 (<https://www.apache.org/licenses/LICENSE-2.0>).
  Copyright (c) PaddlePaddle Authors. The ONNX file is downloaded unchanged
  from the pinned revision and checked against its SHA-256 before use.
