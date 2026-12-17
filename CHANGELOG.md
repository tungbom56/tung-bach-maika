# Changelog

## 0.1.0-alpha — Phase 0 (chưa phát hành, chưa kiểm thử loa thật)

- Audit text-only hai repository tham khảo
  (`loa-maika-home-assistant`, `maika-direct`), cả hai đều MIT.
- Lập giả thuyết chẩn đoán lỗi MAIKA Direct V0.4.0 hiển thị 0 loa
  (chưa kiểm chứng trên Home Assistant thật).
- Dựng khung repository HACS độc lập: `custom_components/tung_bach_maika/`
  với manifest, const, `__init__` tối thiểu, config flow dừng an toàn ở
  trạng thái alpha, strings/translations vi+en, services.yaml trống.
- Chưa có: xác thực tài khoản, phát hiện loa, entity, media player,
  cast/TTS, voice/Assist, sidebar LOA MAIKA.
- Gate tiếp theo: Gate 1 — nhận diện ít nhất một loa thật (Phase 1).
