# YuNet face detector (OpenCV Zoo)

DubFlow uses this face-detection model to find the presenter, interview and
talking-head stretches of documentary footage, so a scene that does not ask
for a person never gets one (ADR-0064). It only finds where faces are; it
never recognises who anyone is, and nothing about a face leaves the computer.

- Model: `face_detection_yunet_2023mar.onnx`, YuNet as published in the OpenCV
  Zoo (<https://github.com/opencv/opencv_zoo>, file
  `models/face_detection_yunet/face_detection_yunet_2023mar.onnx`, revision
  `f12e12798e8314f7c074a6656816c048dcc95b7a`, 232 589 bytes).
- Original model: libfacedetection.train (<https://github.com/ShiqiYu/libfacedetection.train>).
- License: MIT License (<https://github.com/opencv/opencv_zoo/blob/f12e12798e8314f7c074a6656816c048dcc95b7a/models/face_detection_yunet/LICENSE>).
  Copyright (c) 2020 Shiqi Yu. The ONNX file is downloaded unchanged from the
  pinned revision on first use and checked against its SHA-256 before use.
- Approved by the project owner on 2026-12-03 for this one file.
