# Thông báo giấy phép bên thứ ba / Third-party notices

Gen✓Sub dựa trên [Buzz](https://github.com/chidiwilliams/buzz) của Chidi Williams. Mã nguồn Buzz và các sửa đổi Gen✓Sub trong kho này dùng giấy phép MIT, với thông báo bản quyền trong [LICENSE](LICENSE). Bản phân phối ứng dụng đóng gói cùng PyQt6 theo **GNU GPL phiên bản 3**. Từng thành phần giữ giấy phép và thông báo bản quyền của mình.

Gen✓Sub is based on Buzz by Chidi Williams. Buzz and the Gen✓Sub modifications in this repository are MIT-licensed. The application distribution with PyQt6 is subject to **GNU GPL version 3**. Individual components retain their respective licenses and copyright notices.

## Các thành phần của bản Windows CPU / Windows CPU components

| Thành phần | Giấy phép hoặc thông báo | Nguồn |
| --- | --- | --- |
| Buzz và các plugin trong kho | MIT. Bản quyền gốc được giữ trong `LICENSE`. | [Buzz](https://github.com/chidiwilliams/buzz) |
| PyQt6 6.11.0 | GPL-3.0-only đối với wheel dùng trong bản cài này. | [PyQt6](https://pypi.org/project/PyQt6/6.11.0/) |
| Qt 6.11.1 (`PyQt6-Qt6`) và `PyQt6-sip` 13.12.0 | Wheel Qt theo LGPL v3, kèm điều khoản riêng cho mã bên thứ ba. PyQt6-sip theo BSD-2-Clause. | [Qt](https://pypi.org/project/PyQt6-Qt6/6.11.1/) · [Qt licensing](https://doc.qt.io/qt-6/licensing.html) · [Qt Multimedia attributions](https://doc.qt.io/qt-6.11/qtmultimedia-attributions.html) · [PyQt6-sip](https://pypi.org/project/PyQt6-sip/13.12.0/) |
| FFmpeg 7.1.3 trong Qt Multimedia | DLL trong wheel Qt 6.11.1 Windows x64 báo LGPL-2.1-or-later. Bản này bật network, PIC, zlib và liên kết động. | [FFmpeg 7.1.3](https://github.com/FFmpeg/FFmpeg/tree/n7.1.3) · [Qt FFmpeg attribution](https://doc.qt.io/qt-6.11/qtmultimedia-attribution-ffmpeg.html) |
| FFmpeg và FFprobe 8.1 độc lập | LGPL-2.1-or-later chỉ áp dụng cho cặp Windows CPU đã xác minh theo các điều kiện phát hành bên dưới. | [FFmpeg 8.1](https://github.com/FFmpeg/FFmpeg/tree/n8.1) · [FFmpeg license](https://github.com/FFmpeg/FFmpeg/blob/n8.1/LICENSE.md) |
| Các thư viện liên kết với FFmpeg độc lập | LAME LGPL, zlib Zlib, Opus BSD-3-Clause, dav1d BSD-2-Clause. Bản ghi khi liên kết cũng xác định gói runtime của GCC/MinGW-w64 đã dùng. GCC runtime có ngoại lệ GCC Runtime Library Exception. Xem giấy phép trong mã nguồn MSYS2 đúng phiên bản. | [LAME](https://lame.sourceforge.io/) · [zlib](https://zlib.net/zlib_license.html) · [Opus](https://opus-codec.org/license/) · [dav1d](https://code.videolan.org/videolan/dav1d) · [MinGW-w64](https://www.mingw-w64.org/) · [GCC exception](https://www.gnu.org/licenses/gcc-exception-3.1.html) |
| faster-whisper và CTranslate2 | MIT. Bản Windows có bản vá cho faster-whisper và CTranslate2 4.9.0+buzzcpu được biên dịch từ nguồn. CTranslate2 cũng chứa cpu_features, spdlog, ruy và cpuinfo với thông báo đi kèm. | [faster-whisper](https://github.com/SYSTRAN/faster-whisper) · [CTranslate2](https://github.com/OpenNMT/CTranslate2) |
| PyTorch 2.8.0+cpu và TorchAudio 2.8.0+cpu | BSD-3-Clause, kèm thông báo riêng cho thư viện bên thứ ba nằm trong wheel CPU. | [PyTorch](https://github.com/pytorch/pytorch/tree/v2.8.0) · [TorchAudio](https://github.com/pytorch/audio/tree/v2.8.0) |
| OpenAI Whisper và các trọng số Whisper | MIT. Trọng số tiếng nói mặc định tải khi sử dụng. Bản large-v3-turbo đã chuyển đổi cho CTranslate2 cũng công bố MIT. | [OpenAI Whisper](https://github.com/openai/whisper) · [Bản chuyển đổi large-v3-turbo](https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo) |
| whisper.cpp, GGML và Silero VAD | MIT. Bộ cài có whisper.cpp và checkpoint Silero VAD đã chuyển định dạng GGML, khác với mô hình Whisper tải lần đầu. | [whisper.cpp](https://github.com/ggml-org/whisper.cpp) · [Silero VAD](https://github.com/snakers4/silero-vad) · [Checkpoint VAD đi kèm](https://huggingface.co/ggml-org/whisper-vad/tree/9ffd54a1e1ee413ddf265af9913beaf518d1639b) |
| NVIDIA NeMo ASR 2.8.0rc2 | Apache-2.0. Bản Windows có bản vá cho NeMo. Kiểm tra điều khoản và thông báo của từng checkpoint tải thêm. | [NeMo](https://github.com/NVIDIA-NeMo/NeMo) |
| whisper-diarization và deepmultilingualpunctuation | BSD-2-Clause và MIT tương ứng. Bản Windows có bản vá cho whisper-diarization. | [whisper-diarization](https://github.com/MahmoudAshraf97/whisper-diarization) · [deepmultilingualpunctuation](https://github.com/oliverguhr/deepmultilingualpunctuation) |
| ctc-forced-aligner (`11855d1`) | Mã theo BSD-2-Clause, Copyright (c) 2026, Mahmoud Ashraf. Mô hình mặc định dựa trên MMS-300M của Meta, theo CC-BY-NC 4.0 và chỉ dùng cho mục đích phi thương mại. Ứng dụng tải mô hình khi chạy tính năng Nhận diện người nói. Bộ cài không chứa mô hình này. | [LICENSE của tác giả](https://github.com/MahmoudAshraf97/ctc-forced-aligner/blob/main/LICENSE) · [README tại commit](https://github.com/MahmoudAshraf97/ctc-forced-aligner/blob/11855d1de76af2b490dd2e8e2db2661805ae90a0/README.md#license) · [Mô hình mặc định](https://huggingface.co/MahmoudAshraf/mms-300m-1130-forced-aligner) · [MMS-300M của Meta](https://huggingface.co/facebook/mms-300m) |
| CPython, OpenSSL và Microsoft Visual C++ Runtime | Python Software Foundation License và các thông báo kèm CPython. OpenSSL 3 theo Apache-2.0. DLL Microsoft theo điều khoản phân phối Microsoft Visual C++ Runtime. | [CPython](https://docs.python.org/3.13/license.html) · [OpenSSL](https://www.openssl.org/source/license.html) · [MSVC redistribution](https://learn.microsoft.com/en-us/cpp/windows/redistributing-visual-cpp-files) |
| SDL2 2.28.5, PortAudio, sounddevice và SoundFile | SDL2 theo Zlib. PortAudio theo giấy phép kiểu MIT, sounddevice theo MIT. SoundFile theo BSD-3-Clause và libsndfile trong wheel theo LGPL-2.1-or-later, kèm thông báo riêng của codec đi cùng. | [SDL2](https://github.com/libsdl-org/SDL/tree/release-2.28.5) · [PortAudio](https://www.portaudio.com/license.html) · [sounddevice](https://github.com/spatialaudio/python-sounddevice) · [SoundFile](https://github.com/bastibe/python-soundfile) |
| lameenc 1.8.1 | LGPL v3. Wheel này là một thành phần riêng bên cạnh LAME được liên kết vào FFmpeg. | [lameenc](https://pypi.org/project/lameenc/1.8.1/) |
| NumPy, SciPy, transformers, tokenizers, Hugging Face Hub, ONNX, ONNX Runtime, Demucs, librosa, Numba và yt-dlp | NumPy và SciPy theo BSD-3-Clause. transformers, tokenizers, Hugging Face Hub và ONNX theo Apache-2.0. ONNX Runtime và Demucs theo MIT. librosa theo ISC, Numba theo BSD-2-Clause và yt-dlp theo Unlicense. Xem thông báo trong wheel cho mã được vendored và phụ thuộc bắc cầu. | [Phiên bản trong uv.lock](uv.lock) |
| PyInstaller và Inno Setup | PyInstaller bootloader theo GPL-2.0-or-later với ngoại lệ phân phối ứng dụng. Inno Setup theo giấy phép của Inno Setup. | [PyInstaller](https://pyinstaller.org/en/stable/license.html) · [Inno Setup](https://jrsoftware.org/isinfo.php) |

This software is based in part on the work of the Independent JPEG Group. Gen✓Sub dùng nguyên các tệp IJG có trong FFmpeg 8.1.

SDL2 is Copyright (C) 1997–2023 Sam Lantinga. Xem toàn văn giấy phép SDL2 tại nguồn ở trên.

Trong thư mục cài, `LICENSE` và tệp thông báo này nằm cạnh tệp chạy. Các bản văn được gom từ bản build nằm trong `_internal/licenses/`. Thư mục đó có toàn văn GPL v3 và LGPL v3 từ wheel PyQt6 và Qt, thông báo FFmpeg từ cây nguồn khi có, và các tệp LICENSE, COPYING, NOTICE hoặc METADATA từ các wheel được nhận diện trong gói. `METADATA` ghi tên, phiên bản và thông tin giấy phép. Các gói tùy chọn mà người dùng tải sau tuân theo giấy phép của gói hoặc checkpoint tương ứng.

## Giấy phép Silero VAD v6.2 / Silero VAD v6.2 license

Toàn văn MIT cho mô hình `ggml-silero-v6.2.0.bin` đi kèm bộ cài. [Silero VAD v6.2 LICENSE](https://github.com/snakers4/silero-vad/blob/v6.2/LICENSE)

```text
MIT License

Copyright (c) 2020-present Silero Team

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Mã nguồn và việc phải làm khi đăng Releases / Release source and checks

Gen✓Sub dùng FFmpeg để giải mã video và xử lý âm thanh. Các tính năng này không cần mã hóa H.264, nên cấu hình Windows CPU đã bỏ `--enable-gpl` và `--enable-libx264`.

Điều kiện đóng gói Windows CPU là SHA-256 của cả hai tệp chạy phải khớp `ffmpeg-source-receipt.json`. Cấu hình đọc từ chính hai tệp phải khớp bản ghi, tắt GPL và x264, và cả hai tệp phải báo phiên bản 8.1 cùng giấy phép LGPL-2.1-or-later. Có thể kiểm tra cặp tệp trước khi đóng gói bằng `uv run --no-sync python scripts/build_windows_installer.py --check-ffmpeg`, với `BUZZ_CPU_FFMPEG_DIR` trỏ tới thư mục chứa cặp tệp và bản ghi nguồn.

1. Chỉ đăng bộ cài Windows CPU khi cặp FFmpeg/FFprobe trong gói khớp cặp đã xác minh và có ZIP nguồn tương ứng để đăng kèm. Từ thư mục gốc, tạo ZIP cho bản build FFmpeg do `scripts/build_windows_cpu_ffmpeg.sh` tạo.

   ```shell
   uv run --no-sync python scripts/collect_windows_cpu_ffmpeg_sources.py bundle build/windows-cpu/media/ffmpeg-8.1 dist/ffmpeg-8.1-windows-cpu-source.zip
   ```

   ZIP chứa mã FFmpeg đã xác minh, bản ghi SHA-256 của hai tệp chạy, cờ cấu hình, script build và các gói nguồn MSYS2 đúng phiên bản theo thư viện trong bản đồ liên kết, gồm mã upstream và các bản vá đóng gói. Khi phát hành, đối chiếu SHA-256 trong bản ghi với `ffmpeg.exe` và `ffprobe.exe` trong bộ cài rồi đăng ZIP cùng tệp `.exe` ở Releases. Kèm các tệp và hướng dẫn cần thiết để người dùng có thể biên dịch lại và liên kết lại hai tệp chạy với thư viện LGPL đã sửa đổi. [LGPL v2.1, mục 6](https://www.gnu.org/licenses/old-licenses/lgpl-2.1.html#SEC3)
2. Cung cấp mã nguồn tương ứng với **chính bản ứng dụng đã đóng gói**, gồm commit Gen✓Sub, các commit submodule, bản vá, `uv.lock`, script và cấu hình build/cài đặt, PyQt6 GPL 6.11.0 và nguồn tương ứng của các phần GPL/LGPL được phân phối. Với Qt và FFmpeg đi cùng Qt, đối chiếu chính xác wheel, nguồn, cờ biên dịch và thông báo bên thứ ba, đồng thời giữ khả năng thay Qt/FFmpeg LGPL bằng bản tương thích. Đăng tệp nguồn hoặc liên kết tải rõ ràng bên cạnh bộ cài, với quyền tải tương đương. Nếu bản phát hành thuộc trường hợp phải cung cấp thông tin cài đặt theo GPL v3, kèm thông tin đó với nguồn. ZIP ở bước 1 chỉ chứa nguồn cho FFmpeg/FFprobe độc lập. [GPL v3, mục 1 và 6](https://www.gnu.org/licenses/gpl-3.0.html) · [LGPL v3, mục 4](https://www.gnu.org/licenses/lgpl-3.0.html)
3. Đối chiếu danh sách tệp thực tế, các thông báo và điều khoản phát hành của các wheel, DLL và tài nguyên đi kèm. Bổ sung văn bản và thông báo còn thiếu cho thành phần native/vendored, gồm SDL2, PortAudio, Qt Multimedia và các runtime Microsoft nếu có. Khi có bản cài cuối, mở lại thư mục cài để kiểm tra tệp thông báo cùng các văn bản giấy phép trước khi đăng Releases.
