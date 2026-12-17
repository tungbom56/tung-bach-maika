# TÙNG BÁCH MAIKA

Custom integration độc lập cho loa thông minh MAIKA trên Home Assistant,
phục vụ hệ thống TÙNG BÁCH HOME.

- Domain: `tung_bach_maika`
- Sidebar dự kiến: **LOA MAIKA**
- Phiên bản hiện tại: `0.1.0-alpha` (Phase 0)

## Trạng thái — đọc trước khi cài

> **Đây là bản khung Phase 0 (alpha). Chưa có xác thực tài khoản, chưa
> phát hiện loa, chưa có entity/media player, và CHƯA kiểm thử trên loa
> thật.** Config flow hiện chủ động dừng với thông báo alpha thay vì thu
> thập thông tin đăng nhập mà bản này chưa xác minh được.

Không dùng bản alpha này để thay thế integration đang chạy. Không xóa
integration cũ khi chưa có bản thay thế đã nghiệm thu.

## Nguyên tắc

- LOCAL FIRST, 0 paid API, không phụ thuộc máy chủ cấp key của bên thứ ba.
- Không crack key/license; chỉ dùng tài khoản MAIKA hợp lệ và giao thức
  được phép.
- Không giả lập trạng thái thiết bị, không hardcode dữ liệu loa.
- Không ghi token, mật khẩu, OTP vào log.
- Chức năng không được giao thức hỗ trợ sẽ ghi rõ Unsupported.

## Lộ trình theo gate

1. Phase 0 — Audit hai repository tham khảo, chẩn đoán lỗi 0 loa của
   MAIKA Direct V0.4.0, dựng khung HACS (bản này).
2. Phase 1 — Connectivity. **Gate 1: nhận diện được ít nhất một loa thật**
   trước khi làm chức năng phụ thuộc thiết bị.
3. Phase 2 — Core entity + media player. Gate 2: điều khiển loa thật.
4. Phase 3 — Cast audio, TTS, voice → Assist, âm báo xác nhận. Gate 3:
   kiểm thử thật từng chức năng.
5. Phase 4 — Sidebar LOA MAIKA (desktop/tablet/mobile, light/dark).
6. Phase 5 — Tích hợp TÙNG BÁCH HOME (lịch gia đình, nhắc việc).
7. Phase 6 — QA, HACS, backup/rollback, Beta.
8. Phase 7 — Theo dõi ổn định 7 ngày trước khi công nhận V1.0 Stable.

## Cài đặt

Chưa phát hành. Cấu trúc thư mục đã theo chuẩn HACS custom repository
(`custom_components/tung_bach_maika/`), nhưng `documentation` /
`issue_tracker` trong `manifest.json` vẫn là placeholder
(`example.invalid`) cho đến khi dự án có repository công khai của riêng
mình. Chỉ cài thủ công để xem khung; bản này chưa thêm được tài khoản.

## Tham khảo và giấy phép

Dự án nghiên cứu hai repository mã nguồn mở sau ở mức đọc tài liệu/mã để
hiểu giao thức và đối chiếu chức năng; mã trong repository này là mã gốc
tự viết:

- `trankhanhduy2929-beep/loa-maika-home-assistant` — MIT License,
  Copyright (c) 2026 trankhanhduy2929-beep.
- `nguyentanduyen/maika-direct` — MIT License,
  Copyright (c) 2026 nguyentanduyen.

Xem `LICENSE` của dự án này. MAIKA là thương hiệu của chủ sở hữu tương
ứng; dự án này không phải sản phẩm chính thức của MAIKA.
