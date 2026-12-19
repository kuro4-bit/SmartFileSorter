# Smart File Sorter

Công cụ Python để phân loại tệp trong Downloads và Desktop trên Windows. Giao diện chạy trong trình duyệt trên cùng máy.

## Mở ứng dụng

Cần Python 3.10 trở lên. Mở **Start Smart File Sorter.cmd** hoặc chạy lệnh sau trong thư mục này.

```powershell
python .\app.py
```

Ứng dụng mở [127.0.0.1:8767](http://127.0.0.1:8767) trong trình duyệt. Nhấn **Ctrl+C** ở terminal để dừng. Nếu cổng đang bận, chạy `python .\app.py --port 8768`.

## Dọn tệp

1. Mở **Luật & cài đặt** để sửa đường dẫn nguồn hoặc luật. Mặc định dùng thư mục Downloads và Desktop do Windows cung cấp.
2. Mở **Tổng quan** và bấm **Quét thư mục**. Kiểm tra đường dẫn đích của từng tệp. Bộ cài cũ có ô chọn riêng, mặc định bỏ chọn.
3. Bấm **Dọn ngay** để áp dụng bản xem trước. Tệp trùng tên có thể được đổi thành dạng `ten (2).xlsx`. Nếu đích xuất hiện sau khi quét, ứng dụng báo lỗi cho tệp đó.
4. Bấm **Hoàn tác** ở Tổng quan để trả tệp của đợt gần nhất về vị trí cũ. Với đợt cũ, mở **Lịch sử dọn**, bấm **Xem tệp** để kiểm tra danh sách rồi bấm **Hoàn tác đợt này**. Lịch sử được giữ sau khi đóng và mở lại ứng dụng. Nếu vị trí gốc đã bị chiếm hoặc tệp ở đích đã thay đổi, ứng dụng báo lỗi cho tệp đó. Sau khi xử lý xung đột, có thể thử lại các tệp còn lại.

Ứng dụng quét tệp ở cấp đầu tiên, bỏ qua thư mục con, lối tắt, tệp hệ thống và các đuôi tệp tải dở phổ biến. Bộ cài `.exe` và `.msi` đủ tuổi, mặc định 7 ngày kể từ lần sửa đổi gần nhất, chỉ được chuyển khi bạn chọn. Chúng nằm trong thùng rác của ứng dụng tại `%LOCALAPPDATA%\SmartFileSorter\trash`. Bấm **Mở thùng rác** ở Tổng quan để mở thư mục trong File Explorer. Mở tab **Thùng rác** để chọn từng tệp rồi bấm **Xóa mục đã chọn**. Cả thao tác này và **Dọn sạch thùng rác** đều yêu cầu xác nhận trước khi xóa vĩnh viễn. Tệp đã xóa hiện trạng thái tương ứng trong Lịch sử dọn. Cấu hình và nhật ký hoàn tác nằm trong cùng thư mục dữ liệu.

## Cấu hình luật

- Các luật được xét từ trên xuống. Các nút mũi tên đổi thứ tự ưu tiên.
- Có thể lọc theo Downloads, Desktop hoặc cả hai. Từ khóa trong tên tệp bỏ qua chữ hoa, dấu tiếng Việt và ký tự phân cách. Khi nhập cả từ khóa và đuôi tệp, tệp phải khớp cả hai.
- Thư mục đích có thể là đường dẫn tuyệt đối, ví dụ `D:\TaiLieu\BaoGia\{YYYY-MM}`, hoặc tương đối, ví dụ `Đã phân loại\Hình ảnh\{YYYY-MM-DD}` bên trong thư mục nguồn.
- Các mẫu `{YYYY}`, `{MM}`, `{DD}`, `{YYYY-MM}` và `{YYYY-MM-DD}` lấy giá trị từ ngày sửa đổi tệp.
