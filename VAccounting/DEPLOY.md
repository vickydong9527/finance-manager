# 手机和远程访问(安全版)

账本里是真实的财务数据。**不要不加 HTTPS 就放到公网上。** 下面两种方式,推荐方式 A。

## 方式 A:Tailscale(推荐,不对公网开放)

最简单也最安全:只有你和你授权的人的手机/电脑能连上,公网上没人看得到。

1. 在放账本的电脑(或小服务器)上装 [Tailscale](https://tailscale.com),手机上也装,用同一个账号登录。
2. 在那台电脑上启动账本,监听所有网卡:
   ```bash
   python3 server.py --host 0.0.0.0
   ```
3. 手机浏览器打开 `http://<那台电脑的 Tailscale 名字或 100.x.x.x 地址>:8000`。
4. 想要 HTTPS 和更好看的地址:在那台电脑上运行 `tailscale serve --bg 8000`,然后用它给的 `https://....ts.net` 地址访问。这时请设置环境变量 `VACCOUNTING_SECURE_COOKIE=1`。

## 方式 B:云服务器 + 自己的域名(自动 HTTPS)

适合想让员工或会计也能随时登录。

1. 租一台最小的云服务器(Linux,1 GB 内存够用),装好 Docker。
2. 买一个域名,把它指向这台服务器的 IP(A 记录)。
3. 把项目文件夹传到服务器上,在里面运行:
   ```bash
   echo "DOMAIN=books.你的域名.com" > .env
   docker compose -f docker-compose.https.yml up -d --build
   ```
   证书由 Caddy 自动申请和续期。账本本身不对公网开放,只有 Caddy 能访问它。
4. 打开 `https://books.你的域名.com`,创建登录账号。

安全清单:
- 登录密码要长(12 位以上),每个人单独一个账号;员工只给“查看者”或“会计”角色。
- 服务器只开 80 和 443 端口;系统保持更新。
- 服务器每天自动备份到 `/data/backups`(保留 14 份),但那和账本在同一台机器上。**每月在“设置 → 数据”里下载一份备份,放在别的地方。**
- 登录失败 5 次会暂时锁定;方式 B 已经开启“使用真实访问 IP”,所以不会误伤所有人。

## 把网页放到手机主屏幕

- iPhone:Safari 打开账本 → 分享 → “添加到主屏幕”。
- Android:Chrome 打开账本 → 菜单 → “添加到主屏幕”。

打开后直接进入“拍收据”页:拍照、填金额、选工程单,几秒钟记完一笔。

## 升级

```bash
git pull
docker compose -f docker-compose.https.yml up -d --build   # 数据在 volume 里,不会丢
```
