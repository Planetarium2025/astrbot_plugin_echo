<p align="center"><img src="logo.png" width="180" alt="astrbot_plugin_echo"></p>

# 复读机 astrbot_plugin_echo

让机器人像群成员一样复读：多人说了同一句话时跟着说一遍，或命中关键词时复读。复读内容原样直发，不经过任何文风改写。

## 前置关系

无依赖，可独立安装运行。与本系列其他插件互不影响。

## 安装

1. 将本目录放入 AstrBot 的 data/plugins/ 下。
2. 在管理面板重载插件，配置页会自动生成。
3. 打开总开关 echo_enabled。

## 触发模式

| 模式 | 说明 |
| --- | --- |
| duplicate | 时间窗内，达到指定人数的不同发送者发了相同消息，即复读 |
| keyword | 消息包含关键词列表中的任一项，即复读 |
| both | 两种条件任一满足即触发 |

## 配置说明

| 配置项 | 含义 |
| --- | --- |
| echo_enabled | 总开关，默认关闭 |
| echo_mode | 触发模式，默认 duplicate |
| echo_keywords | keyword 模式的关键词列表，子串匹配 |
| echo_duplicate_threshold | 触发所需的不同发送者人数，最小 2，默认 3 |
| echo_window_seconds | duplicate 统计时间窗，默认 20 秒 |
| echo_repeat_count | 一次触发连续复读几条，默认 1 |
| echo_cooldown_seconds | 同一会话两次复读的冷却，默认 60 秒 |
| echo_send_delay_seconds | 多条复读之间的间隔，默认 0.6 秒 |
| echo_ignore_command_messages | 忽略以 / 开头的指令消息，默认开启 |
| echo_only_group | 仅群聊触发，默认开启 |
| echo_block_llm | 触发后阻止该消息继续走 LLM，默认关闭 |

## 注意事项

- 机器人自己的消息不参与统计，不会自循环。
- 无法识别发送者的消息不参与统计。
