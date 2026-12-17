# Changelog

## 0.2.0-alpha — Phase 1 Connectivity (chưa kiểm thử loa thật, Gate 1 chưa qua)

- Repository độc lập của dự án TÙNG BÁCH MAIKA (không fork, không remote
  tới repo tham khảo, mã gốc tự viết; repo tham khảo chỉ là tài liệu
  giao thức/tính năng). Repository chính thức của chủ dự án:
  https://github.com/tungbom56/tung-bach-maika (public). Mã đã push
  lên branch `main` của repo chính thức ngày 2026-12-17; Gate 1 chưa
  qua.
- `api.py`: đăng nhập SĐT/email + mật khẩu tới cloud MAIKA, token chỉ giữ
  trong bộ nhớ, tự đăng nhập lại khi 401/hết hạn, timeout + retry kết nối,
  phân loại lỗi rõ (sai credential / không tới được cloud / envelope lạ /
  discovery rỗng kèm chẩn đoán).
- `models.py`: chuẩn hóa bản ghi loa, đếm bản ghi trước/sau lọc kèm lý do
  loại bỏ đã redact, nhận diện envelope thay đổi thay vì trả rỗng im lặng.
- Discovery thử tối đa 4 biến thể truy vấn hợp lệ khi 0 loa
  (type+organization → type-only → organization-only → unfiltered) và ghi
  từng lần thử vào chẩn đoán; phân trang tới khi hết trang đầy.
- `coordinator.py`: poll mặc định 60 giây (tùy chọn 15–3600), refresh rỗng
  không ghi đè loa đã biết (giữ dữ liệu cũ + cờ stale + chẩn đoán), callback
  loa mới cho Phase 2.
- `config_flow.py` thật: xác minh login → token → discovery trước khi tạo
  entry; 0 loa thì không tạo entry im lặng mà báo lỗi chẩn đoán tiếng Việt
  và cho thử lại; chống trùng tài khoản; reauth; options chu kỳ quét.
- `diagnostics.py` redact rộng (mật khẩu/token không xuất hiện, login và
  serial đã che). Chưa có entity loa (chờ Gate 1).
- Test offline mock HTTP: toàn bộ test dự án PASS (xem TEST-REPORT.md của
  workspace dự án). Chưa gọi cloud MAIKA thật, chưa kiểm thử loa thật.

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
