# TÙNG BÁCH MAIKA

Custom integration **độc lập** cho loa thông minh MAIKA trên Home
Assistant, phục vụ hệ thống TÙNG BÁCH HOME. Đây là repository riêng của
dự án, mã gốc tự viết — không phải bản fork và không chép mã của dự án
khác. Hai repository cộng đồng chỉ được nghiên cứu ở mức tài liệu/giao
thức để đối chiếu tính năng (ghi nhận ở cuối trang).

- Domain: `tung_bach_maika`
- Sidebar dự kiến: **LOA MAIKA**
- Phiên bản hiện tại: `0.2.0-alpha` (Phase 1 — Connectivity)
- Repository chính thức của chủ dự án:
  https://github.com/tungbom56/tung-bach-maika
  (public; tại thời điểm cập nhật này mã local **chưa được push** lên
  GitHub và Gate 1 chưa qua)

## Trạng thái — đọc trước khi cài

> **Bản alpha Phase 1: đã có đăng nhập tài khoản MAIKA + phát hiện loa
> (discovery) kèm chẩn đoán chi tiết khi 0 loa, nhưng CHƯA kiểm thử trên
> loa thật và Gate 1 chưa qua.** Chưa có entity/media player/sidebar.
> Mục đích của bản này là kiểm chứng Gate 1: nhận diện được ít nhất một
> loa thật trên tài khoản của người dùng.

Không dùng bản alpha này để thay thế integration đang chạy. Không xóa
integration cũ (MAIKA Direct) khi chưa có bản thay thế đã nghiệm thu.

## Nguyên tắc

- LOCAL FIRST, 0 paid API, không phụ thuộc máy chủ cấp key của bên thứ ba.
- Không crack key/license; chỉ dùng tài khoản MAIKA hợp lệ và giao thức
  được phép.
- Không giả lập trạng thái thiết bị, không hardcode dữ liệu loa.
- Không ghi token, mật khẩu, OTP vào log/diagnostics.
- Chức năng không được giao thức hỗ trợ sẽ ghi rõ Unsupported.

## Cài đặt (alpha, kiểm chứng Gate 1)

1. **Backup Home Assistant đầy đủ trước** (Cài đặt → Hệ thống → Backup),
   kể cả khi đã có bản backup gần đây.
2. Cài thủ công: giải nén ZIP phát hành, sao chép thư mục
   `custom_components/tung_bach_maika/` vào `config/custom_components/`
   của Home Assistant, rồi khởi động lại HA.
   Hoặc HACS (sau khi mã đã được push lên GitHub): mở **HACS → ⋮ →
   Custom repositories**, dán
   `https://github.com/tungbom56/tung-bach-maika`, chọn loại
   **Integration**, thêm repository, rồi cài **TÙNG BÁCH MAIKA** và khởi
   động lại Home Assistant. Repository GitHub chính thức đã được tạo
   nhưng bản local hiện tại **chưa push**, nên trước khi push hãy dùng
   cách cài thủ công bằng ZIP ở trên.
3. Vào **Cài đặt → Thiết bị & dịch vụ → Thêm tích hợp → TÙNG BÁCH MAIKA**.
4. Nhập **số điện thoại hoặc email + mật khẩu MAIKA** — đúng định danh
   đang thấy loa trong app MAIKA — ngay trong biểu mẫu của Home
   Assistant. **Không gửi mật khẩu qua chat.** Nếu tài khoản chỉ đăng
   nhập bằng Google, hãy đặt mật khẩu MAIKA trong app trước.
5. Kết quả:
   - **PASS Gate 1**: cấu hình được tạo với tiêu đề dạng
     `MAIKA •••567 (1 loa)` (số loa thật nhận diện được).
   - Nếu đăng nhập được nhưng 0 loa: **không có cấu hình nào được tạo**;
     biểu mẫu báo lỗi kèm chẩn đoán đã che thông tin nhạy cảm (số bản
     ghi thô/được nhận/bị lọc + lý do, các biến thể truy vấn đã thử).
     Hãy gửi lại nguyên văn phần chẩn đoán đó để phân tích — nó không
     chứa mật khẩu/token/serial đầy đủ.
6. Tùy chọn: chu kỳ quét loa 15–3600 giây (mặc định 60) qua nút
   **Cấu hình** của integration. Diagnostics tải từ trang integration
   đã được che thông tin nhạy cảm.

## Lộ trình theo gate

1. Phase 0 — Audit, chẩn đoán lỗi 0 loa của MAIKA Direct, khung HACS. ✅
2. Phase 1 — Connectivity (bản này). **Gate 1: nhận diện ≥1 loa thật.**
3. Phase 2 — Core entity + media player. Gate 2: điều khiển loa thật.
4. Phase 3 — Cast audio, TTS, voice → Assist, âm báo xác nhận. Gate 3.
5. Phase 4 — Sidebar LOA MAIKA (desktop/tablet/mobile, light/dark).
6. Phase 5 — Tích hợp TÙNG BÁCH HOME (lịch gia đình, nhắc việc).
7. Phase 6 — QA, HACS, backup/rollback, Beta.
8. Phase 7 — Theo dõi ổn định 7 ngày trước khi công nhận V1.0 Stable.

## Ghi nhận nghiên cứu và giấy phép

Dự án này là sản phẩm độc lập, không phải bản phái sinh/fork của dự án
nào. Trong quá trình nghiên cứu giao thức và đối chiếu tính năng, nhóm
dự án đã tham khảo tài liệu của hai repository mã nguồn mở sau:

- `trankhanhduy2929-beep/loa-maika-home-assistant` — MIT License,
  Copyright (c) 2026 trankhanhduy2929-beep.
- `nguyentanduyen/maika-direct` — MIT License,
  Copyright (c) 2026 nguyentanduyen.

Mã trong repository này là mã gốc tự viết; xem `LICENSE`. MAIKA là
thương hiệu của chủ sở hữu tương ứng; dự án này không phải sản phẩm
chính thức của MAIKA.
