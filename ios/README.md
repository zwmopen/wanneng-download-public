# 万能下载器 iPhone 客户端

## 当前状态

iOS 源码版本为 5.0.0，显示名为“万能下载器”，发布目标使用兼容 iOS 12 的 UIKit 客户端。新 Bundle ID 为 `com.zwmopen.universaldownloader`；旧版 `com.zwmopen.redsweetpotatodownload` 不会被覆盖，新旧 App 会作为两个应用并存。

**数据迁移说明：**新 App 不会自动读取旧 App 沙盒中的设置、下载历史或文件夹书签。旧 App 的 Documents 文件及自选 Files 目录中的媒体仍留在原处；新 App 不会移动或删除它们。需要保留时，请先在 Files 中复制所需媒体，并在新 App 中重新选择自选目录。确认需要的数据已保存前，不要卸载旧 App。

## 在 Mac 上构建

1. 安装 Xcode 16 或更高版本，以及 [XcodeGen](https://github.com/yonaskolb/XcodeGen)。
2. 在本目录执行 `xcodegen generate`。
3. 打开生成的 `UniversalDownloader.xcodeproj`，确认 Bundle ID 为 `com.zwmopen.universaldownloader`，再选择自己的 Team。
4. 连接 iPhone，先运行 Debug，按 `IOS-ACCEPTANCE.md` 完成真机验收。
5. 通过后再 Archive，使用 TestFlight、Ad Hoc 或 App Store 分发。

## 数据位置

- 默认下载：当前 App 的 Documents/万能下载器，可在“文件”App 中看到；同一 Bundle ID 的后续升级继续保留。旧 App Documents 中的文件留在旧 App，不会自动迁到新 App。
- 自选目录：使用系统文件夹选择器保存持久书签，写入期间启用 security-scoped access；更换 Bundle ID 后需在新 App 中重新选择并授权目录。
- 历史与设置：Application Support/history.json、UserDefaults 和目录书签保存在当前 App 的本机沙盒中；不同 Bundle ID 之间不会自动共享或迁移。

## 安全边界

只处理用户有权保存的公开内容；不使用账号、密码或 Cookie，不绕过访问控制，不移除作者嵌入媒体的署名。

---

## 📝 变更记录

| 日期 (时间) | 执行者 | 记录 |
|---|---|---|
| 2026-09-17 23:11 | 💻 本地 PC / 反重力 | 初始化创建文档并补齐变更记录历史 |
