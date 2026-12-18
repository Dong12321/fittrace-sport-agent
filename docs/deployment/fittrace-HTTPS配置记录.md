# fittrace.icu HTTPS 配置记录

日期：2026-11-24。对外目标：`https://fittrace.icu`。

## 已完成

- 公共DNS查询确认根域名A记录为101.201.105.223；部分递归解析仍可能有负缓存。
- 核对用户提供的PEM证书与私钥匹配；覆盖fittrace.icu和www.fittrace.icu，不覆盖api.fittrace.icu。
- 证书有效期至2027-02-22（北京时间），须在到期前续签并部署；本次没有设置自动续期。
- 通过SSH传输证书到`C:\CourtwiseProxy\nginx-1.30.7\conf\certs`，目录仅SYSTEM和Administrators可访问。
- Nginx配置已备份为`conf/nginx.before-fittrace-20261124.conf`。
- 使用`nginx -t`验证新配置，借助一次性SYSTEM计划任务热重载成功，随后移除该临时任务。
- Nginx监听443，启用TLS1.2/1.3，代理到服务器127.0.0.1:18000；域名HTTP请求308跳转HTTPS。
- Windows防火墙已添加`Courtwise-HTTPS-Inbound`，允许TCP443。
- 本地启动入口`对外访问.cmd`已更新为PublicOrigin=https://fittrace.icu，并重启项目本地服务及SSH隧道，数据仍保存在本机。

## 验证结果

- 在ECS上使用`curl --resolve fittrace.icu:443:127.0.0.1 https://fittrace.icu/api/health`，未跳过证书验证，返回200和status=ok。
- 本机来源校验：Host=fittrace.icu、Origin=https://fittrace.icu，使用不存在的测试账号返回预期401；无关Origin返回403。
- 用户配置安全组TCP443允许规则后，外部使用固定IP并保留域名SNI的HTTPS请求通过证书校验，健康接口返回200；公网443连通性已验证。
- Google公共DNS返回fittrace.icu的A记录101.201.105.223；本机普通域名访问仍出现无法解析，因此不将固定IP测试冒充完整的常规域名访问验收。
- 外部HTTP请求返回308及正确的HTTPS Location。

## 后续验收

安全组TCP443曾通过外部连接验证；该记录不能替代后续持续可用性检查。最新复测已出现阿里云域名备案拦截，见下节。备案接入完成后重新直接请求https://fittrace.icu/api/health，再用手机独立网络与微信小程序检查。

微信服务器域名的request、uploadFile、downloadFile三栏统一使用https://fittrace.icu，不带/api路径。小程序后台是否接受域名、备案情况与真机网络仍需分别验收。

备案与小程序发布类目未在本次操作中完成或核验；HTTPS技术配置成功不代表已具备公开发布资格。小程序前端仍需后续开发。

源配置：`docs/deployment/nginx.fittrace.conf`。私钥不存入仓库、报告或聊天。

## 微信域名配置后的最新复测

- 微信截图确认request、uploadFile、downloadFile均已保存https://fittrace.icu，其他项留空，配置与当前方案一致。
- 正常DNS已能解析目标，Google公共DNS也返回101.201.105.223。
- 服务器内部HTTPS健康检查仍为200，443及本地反向隧道正常。
- 最新外部域名TLS握手被重置；携带Host=fittrace.icu的HTTP请求得到403，Server=Beaver，响应HTML标题为`Non-compliance ICP Filing`，正文指向阿里云备案拦截页面。
- 当前公网域名未连通，明确卡点是备案/备案接入拦截，不能继续将其归因于微信白名单或443未放行，也不能沿用较早的200结果宣布最终验收通过。
- 后续需用户在阿里云ICP备案控制台处理首次备案或接入备案；截图中的按量付费ECS不直接满足申请备案资源条件，应先通过官方资源检查确定是否需转包年包月3个月及以上。本次未代用户变更计费、购买资源或提交身份材料。

## 2026-11-25 内部小程序测试结果（用户反馈）

- iPhone手机流量、真机调试二维码下，HTTP公网IP健康检查成功。
- 后台体验版二维码普通模式报`url not in domain list`；用户在体验版开启调试后反馈HTTP连接成功，HTTPS域名仍失败。
- 内部联调可继续验证`http://101.201.105.223`，但限定为显式调试模式及非敏感测试数据；其他测试成员和设备需分别验证。未宣称普通体验模式、正式发布或HTTPS域名验收通过。
