Dựa trên [Buzz](https://github.com/chidiwilliams/buzz) của Chidi Williams

# Gen✓Sub

**Gen✓Sub: giọng nói thành chữ và phụ đề, offline, miễn phí**

Gen✓Sub chạy trên máy tính của bạn. Sau khi tải mô hình, bạn có thể chép lời tệp có sẵn hoặc ghi âm mà không cần Internet.

- Chép lời từ tệp âm thanh, video hoặc micrô.
- Xuất phụ đề SRT, VTT hoặc văn bản TXT.
- Dịch lời nói sang tiếng Anh. Khi muốn phân biệt nhiều người trong bản chép lời, bật **Nhận diện người nói**.
- Chọn giao diện tiếng Việt, Anh, Hindi, Indonesia, Bồ Đào Nha (Brasil) hoặc Tây Ban Nha.

## Cài đặt trên Windows

Bạn cần Windows 10 hoặc 11 64-bit (x64). Khuyến nghị RAM từ 8 GB và vài GB dung lượng trống. Bản cài chỉ cần CPU.

1. Mở trang [Releases của Gen✓Sub trên GitHub](https://github.com/Tutoolvn/gensub/releases). Mở bản phát hành mới nhất, kéo xuống **Assets** và tải tệp cài đặt có đuôi `.exe`.
2. Mở tệp vừa tải. Nếu Windows SmartScreen hiện cảnh báo, hãy kiểm tra bạn đã tải từ mục **Releases** chính thức của Gen✓Sub, rồi bấm **Thêm thông tin** (*More info*) → **Vẫn chạy** (*Run anyway*).
3. Làm theo hướng dẫn trên màn hình. Mở ứng dụng từ menu **Bắt đầu** (*Start*) và chọn ngôn ngữ giao diện.
4. Thêm một tệp hoặc mở chức năng ghi âm để bắt đầu. Lần đầu chép lời, giữ kết nối Internet để tải mô hình mặc định, khoảng **1,62 GB**. Khi tải xong, bạn có thể dùng lại mô hình khi ngoại tuyến. Bạn có thể chọn mô hình nhỏ hơn để giảm dung lượng tải.

## Ảnh chụp và kết quả quét

- Ảnh chụp màn hình sẽ được thêm tại `share/screenshots/gensub-vi.png`.
- Liên kết kết quả quét bộ cài trên VirusTotal sẽ được thêm cùng bản phát hành.

## Ủng hộ

- Liên kết GitHub Sponsors sẽ được bổ sung.
- Mã QR ủng hộ sẽ được bổ sung tại `share/sponsors/gensub-qr.png`.

## Giấy phép và ghi nguồn

Buzz và các sửa đổi Gen✓Sub trong kho này dùng giấy phép MIT. Bản phân phối ứng dụng đi kèm PyQt6 chịu GPL v3. Xem [LICENSE](LICENSE), [thông báo giấy phép bên thứ ba](THIRD_PARTY_NOTICES.md) và [README gốc của Buzz](README.buzz.md).

Tính năng **Nhận diện người nói** tải mô hình MMS của Meta theo CC-BY-NC 4.0, chỉ dùng cho mục đích phi thương mại.

## English

Gen✓Sub turns speech into text and subtitles on your computer. It is free and works offline for local files and microphone recordings once the model is downloaded.

- Transcribe audio or video files and record from a microphone.
- Export SRT or VTT subtitles and plain text (TXT).
- Translate speech into English and identify speakers in transcripts.
- Use the interface in Vietnamese, English, Hindi, Indonesian, Brazilian Portuguese or Spanish.

### Install on Windows

Use 64-bit Windows 10 or 11 (x64). We recommend at least 8 GB of RAM and several GB of free storage. The app runs on the CPU.

1. Open the [Gen✓Sub GitHub Releases page](https://github.com/Tutoolvn/gensub/releases), select the latest release and download the `.exe` installer under **Assets**.
2. Open the installer. If Windows SmartScreen displays a warning, confirm you downloaded the file from the official Gen✓Sub release, then choose **More info** → **Run anyway**.
3. Follow the setup prompts. Open the app from the **Start** menu and choose your interface language.
4. Add a file or start a recording. Keep your Internet connection on while the default transcription model downloads on first use, about **1.62 GB**. You can then reuse it offline or choose a smaller model to reduce the download size.

### Screenshots, scan results and support

- The screenshot will be added at `share/screenshots/gensub-en.png`.
- The VirusTotal installer scan link will be added with the release.
- The GitHub Sponsors link and QR code will be added. The QR code path is `share/sponsors/gensub-qr.png`.

### Licenses and credits

Gen✓Sub is based on Buzz by Chidi Williams. Buzz and this repository's Gen✓Sub changes are MIT-licensed. The application distribution with PyQt6 is subject to GPL v3. See the [MIT license](LICENSE), the [third-party notices](THIRD_PARTY_NOTICES.md) and the [original Buzz README](README.buzz.md).

**Speaker identification** downloads Meta's MMS model under CC-BY-NC 4.0 for non-commercial use only.
