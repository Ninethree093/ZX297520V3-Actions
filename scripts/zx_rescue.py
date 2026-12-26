#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
zx_rescue.py - ZX297520V3 (ZTE UZ901 / MF920U 等同平台设备) 一键救砖 / 刷机脚本

把整套"短接 BOOT+1.8V -> BootROM 下载 -> openloader 两段式 RAM 引导 ->
uboot_failsafe Web 界面 -> 写入 flash"的救砖流程封装成一个可单文件分享的脚本。
零第三方依赖：串口直接调用系统 API（Windows kernel32 / Linux·macOS termios），
不需要 pip install 任何组件；引导文件（openloader + uboot_failsafe）已内嵌。

适用设备范围
------------
  * 主验证设备：UZ901 随身 WiFi (主板 V1.6)，SoC ZX297520V3（Cortex-A53 r0p4，AArch32 模式、无 VFP/NEON），
    8MB SPI NOR (ZD25LQ64A)，32MB RAM，6 分区 (zloader / nvrofs / uboot /
    imagefs / rootfs / userdata)。
  * 兼容范围：其它 ZX297520V3 + SPI NOR 的 ZTE 设备，只要 BootROM 下载协议
    一致、允许 RAM 引导 openloader + uboot_failsafe 即可。脚本连接后以设备
    /get_flash_info 与 /get_partitions 的回报为准校验闪存容量和分区大小，
    不写死 8MB / 分区表（UZ901 的 8MB 布局只用于本地预检和提示）。
  * 不适用：ZX297520V3 的 NAND / eMMC 版本（failsafe 只支持 SPI NOR）、
    其它 SoC、zloader 分区（脚本拒绝写）。

典型用法
--------
  python zx_rescue.py                 # 交互式菜单（双击桌面脚本走这里）
  python zx_rescue.py menu            # 同上
  python zx_rescue.py flash rootfs_flash.bin           # 刷 rootfs（最常用）
  python zx_rescue.py flash full_flash_8M.bin --part full --yes   # 整片恢复（高危）
  python zx_rescue.py ramboot --browser               # 只进 Web Failsafe 并自动开浏览器
  python zx_rescue.py ramboot --no-browser            # 只进 Web Failsafe，手动开浏览器
  python zx_rescue.py backup full -o my_backup_8M.bin
  python zx_rescue.py status
  python zx_rescue.py self-test

设备进入下载模式（一次性硬件动作，脚本会一直等）
------------------------------------------------
  1. 拆后盖，找到主板背面 4 个调试焊盘：BOOT / TX / 1.8V / RXD；
  2. 拔掉 USB、断电池；
  3. 用镊子把 BOOT 与 1.8V 短接并保持；
  4. 插入 USB 上电，Windows 设备管理器出现 "DL1 Interface (COMx)" 后松开短接；
  5. 脚本会自动识别 DL1 串口并完成后续全部步骤。
  Windows 10/11 自带 usbser 驱动，通常插上就能出现 COM 口；Linux 需 dialout 组权限。

脚本内嵌的引导文件（可用 --stage1 / --stage2 换成自己的文件）
------------------------------------------------------------
  stage1  openloader_up_hdr.bin  4384 B   sha256 c7a9f19a...a1b787
          zx297520v3-mainline/openloader（带 0x1B8 引导头，entry 0x000821B9）
  stage2  uboot_failsafe.bin    301480 B  sha256 705b1587...b530
          WifiChan/7520v3-u-boot 的 ZX297520V3 Web Failsafe U-Boot（RNDIS + Web）
  可选 --usb-bulk 走 libusb 原始 USB bulk 端点（需要自己装 pyusb + WinUSB 驱动，
  默认串口模式不需要任何额外组件）

协议与致谢
----------
  - BootROM/openloader 两段式下载协议（含 CVE-2026-40003 "Joselito" secure boot
    bypass）参考 zx297520v3-loader 与社区脚本 zx_ramboot5.py；
  - uboot_failsafe 的 HTTP 接口：/upload /flash_step /backup /get_flash_info
    /get_partitions /get_bootargs /memtest /reboot；
  - 本脚本仅用于你自己拥有的设备，刷机有风险，操作前务必备份整片 flash。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import socket
import struct
import sys
import threading
import time
import urllib.error
import urllib.request
import zlib

VERSION = "1.1.0"

# ---------------------------------------------------------------------------
# Embedded bootloader payloads (zlib + base64, verified against sha256 below)
# ---------------------------------------------------------------------------
STAGE1_NAME = "openloader_up_hdr.bin"
STAGE1_SHA256 = "c7a9f19a00f2a664c47ce85f6ace049b7ff48430c89fc7e1017f244ba4a1b787"
STAGE2_NAME = "uboot_failsafe.bin"
STAGE2_SHA256 = "705b15870758c125f4e64cbc5bfe9e86ba2f7309fde6be35312d62c5c979b530"

_STAGE1_ZB64 = (
        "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"
)
_STAGE2_ZB64 = (
        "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"
    "Ue0feYak+UnvPqRT93MMcHIbwr0Ivt/DQJ+HN5o0r4T1o42Kc8uzzFw7rmfWJX0+exK22jcpH2YTbYz2+Rt7Jda03qM++xLFl6dP"
    "6lXzIkTCYd4PfZ2ItKFD1sd6Ac6CQZ6Xo41hjPKLCdUkvVdv7/fjjHAPAFaaeb7BWulR5gOseAJ84WTZF/CjoDE5Gh8TT9LGNvpE"
    "RWcK0ScD9OQtwE4O9qeIqb4qmYK2NGUL8/1yyE+xD0WxpNeu+0GbbBnqLJR1Krsd+YRosxu5EmFls5rLmc3ck47cI9/SfNs95Bkw"
    "HynIXYT9PbnKLkR693puv/97SPPMUodiKbmGPqWdecDX2r/B56v8+yl6N/bbyIS8X6LNO3eN6Hq0WfkZ+7xjB+fuEmUDkvo7vR9O"
    "0bZu7p/fanjdCNgu1vzuUq2vqtf7gHxBSL+r0+9q8I7+qCdArqNeb5FQPp9R1Lla1xml7I402jWfi6g+y/Mn0aZDlIk+Jy0hPrBX"
    "eEp2qJXyCnHh7yLcww7xQBd9eJ7G2PYgOAhHEb5EyG/RMFzDfd/oUdZ7tkntfcqyTzdJfxHExYGQucETsUony1zu8N3tTWoNsqIp"
    "g/3iun6i5+19sUfpQFHvFePY76R7QZaSfwv1mvG+jLPOUb6JQ7S9iXP0vngtPXuc0tdx3M0bKc8qn0pJ17jGLG82ecOGL0/bZq3X"
    "px/A3ORoPp7+NAHwLvSfIy7kmMiLXoAxfx4S8nyQTd6d/mV4txAwwD7TZ/oEwgTgj74bMzeSD0m6f2tStoq8qBMcpHEYaRL5ho1n"
    "9p81I4/gnkF/j1Z5roj5bC1nx/z5Bn5YgLZN0Jk+XTHavQ7lQjWNUk9z7RlKjh+Jcf+bcHaeLcRLoeo6j2nhavobz8lEqGNTZ1jT"
    "T6L/Eeo2q5PgPdj/jd7DSIOs7h6/kXxa0r2vydfH1oGXdYKW1iMQj5uAuzD6e0NQ5TlO+04GxAjIq8oPNiztlNhrPKOB8qadAMg6"
    "hVi/LvYhCp7n6DohdV4noKwpdRAok10oZWtfZwEZKytLt/kjtLdA44V5mB/O0eUIxAOkjaS7pdqv6+Iz+vZ9biF5Xe07KdffkrZ8"
    "t558jN7317YoXrZSy2jEz788Q/EQLLME8VLlH1NYhrqWSF5Y4cIQbSqWkpd4JoowNemMfl93nnMej35VWvrsM+aX/jQdGxSeIg9J"
    "Hdt3zuj3/woDNn6jz5CE7dYs0OysSg2316CvN7Uo3OPLlBz/RWco/CPPKCE+QveXMslM3d/BvbTTsx9yvryQpfpG2Ga/KvBu8wYh"
    "9VN+v04+Y2A/6rKiGkZvQR84bz9rUT5WbJtygJFS5weE9i2qA0zlUx8Qm+sUY0+MJJ6r6de1/dwm3a7JYGOXZmv7bQlo5Jp12rZT"
    "nQpS5sny9V14V6ffXRF1Cnk2FHsjcxp1VejvEvHM2wFbzyX6HI41ZUlfW60fLNI8SR11Jah7RjQV7JH7Xvo57kAa6RFo2g1SfzYD"
    "OIX2NPahIkY+qNWriE3HXNVJ+zHvSPlA+0eWar0D5+6BsX13EwGe6cN7A+hfA/bkyiBtqEKew6kv/i/tV6lgM+n+YLQqBzlI4gja"
    "dmo1v0R9DX0RajHnq1qUvw35CMrN+dZab1JNk+fDg9Dzu1iex5yv+At7Q5+uzJev+nAiaFwh7+zQtPM8nvPGushyehzZWk+q8rR6"
    "frm9X/Z2/dsA/51eyM7vAJbeof9k9TSnE88Lf5CSPqNOVPE/Iu4Em7KznZDmezj2TwF7+ZCns+IzHPK/uZC385T+4CXq100tF78v"
    "9qX3nqn4JGU3SHoj11EHG0tjL0Yg847L0n38dG3/Xnzf3pc+TelCJT5YQJl/bd++k36wM5Dm6jTSWfI9eXqeYr4fD9LZH9o1jPbV"
    "bn404e6jT+6oTGQmwkPbtm1jnGtUq/eqXhOJn7hm/jkX7KWSgWtBXfEY1MW1Xaz1IfTJW9TR6AXHbTns6x+HDfSXIv7V51eEvhvL"
    "53e4r/adsitN3ddi4NngrHWHOW/0+5U8nV7v1+TZbuUL8ne8q8bao0/GBPAfOZJfrqHfobTvPaZ1cR7/a16Jura09g0lv0qb4RqM"
    "fVuL1hHH5bkziVtp214E+FhE+IhNc6rxnD4rlW7KynIWAD5ylcz9EvWnUg8C/jxb3TUn/elJF41Ug5x36nhytJ6f83cYfJNPz3mH"
    "1Adfsy6Sd6T8o+dK+H6M9vK+eSNdKxUKp9x8JnmTVs+Hk5YK0b2Usr21R96RNETqENR7xpeKfR71YzWQPQCTmaVil5TZaLcIiwLO"
    "W+4rpnP4Ccw55X3yPdegDfqSnVmh5vYgdbOaN/DpFNec+kQ5n+2pDM8uidQsV+ova5QuVsTBj7QnvZPR3nmAN8LpJWsV30E6nmtV"
    "Ooa9wqWOAXO2fJLRVsfzIZy/EqH86P/jXdA18Iv0u5yIvEEr6VjtUz1/HxRhrzas76ex5AuOAQbOWt9vh/HPGPFctXFObYbjIO9J"
    "3qEM80ra8gu739/tSZQ/CeX/LvWA4DEAhyM1n5SHvD8PiO486pCjyrZB/moR+JOM9JusypRI/OZI/LuYbaGPJspV0Gc11ir1MKAB"
    "wb9R54U8r52u2t4r7zaYB14DMrK9sljEVnn/oe1W+7FGl2qdMNYj90Vta2a9P0d6UTQpdYYdgPGDCJ/qvd6sfSv9/T7tXe4tJ7OE"
    "/uWU0WI8W5LwSEeXgZ+eZyk+U/J4utwiS5Wd8K6+L60aZVGuxNrlLRAJeecI7bgVG1RZqYdDXdMs5Qc4xVJ+gJPxnKH3NfUd9J05"
    "z+IZ9mZvosW7ypq9c/CswnMCngtizd7TJ+9LL2CZ8bXyHknq4v02T0F74McOnWYpO1DvlH6/b9JO3vlSKK7tw1G+X0EN6rsK8E88"
    "RJ3uMqv58Rrio3Hrfp9vJx7/FnCc5AGHF8pzBTVmwluG/FehLuok8vGf8rAxsdCl3cBEeFueSUoCjzRLXkbaRAC/5wIWeAYpbBfy"
    "LGLWEHnGah1oJOTgCuV/RH6n2ee/Ue5U0mmLZwEAo+T1WRfqHqP1g6TpxAUbNQ0ol/4Vzd6606WuPUM7WgLhWdpV0Rf6jdNf2AB+"
    "CFsJb09v70uSdppKtz9U18OzKdTHXiVqCktEwpP+z/K+k0LejyHx7UrA2gPSV6LJe0X6FM9PA0ZLX5W4Q+HvP6O+/dR9GK1H6L80"
    "Uvset0o+otlbfDplBvQxnvAOavoixFopU0BWKgSMBVcsqJX729D8Gc98/gvaDpScLO2xr5Q4h+/U9nWePanBOHkGjPxLYFzTYepq"
    "sZbeYJ9HAD+8t19PkzsspvanT7fYr5Ro7ZxyupbZAd/Zeo4S6OsLlIHBM7wn5+g6zNF1hQPnB7xQKXkc3gWTrXFTCerw+ZL5GOe3"
    "OG/2HvqbSj2AlPGlTIF9p8cymDIK+nOh1i2YA85T0DYWspq8IsDgZ81Ktu7SOhjWk4/3HzX332M5bL0bmbBe6RopK/8AY1uEcJr0"
    "XYkV0oZEHfBPlU9l3xl26tZ5FoJ1fPhFb69ffhbKVunyOk/Qz0OZhWtFvnsgb0HbEvWZlBXL3+ntJjyMa/Ttg0lpb6Mv22DJAyXc"
    "UPXLXjjGtcNeWq/u7FN8RaM3CfJ3iHdv6jNl5BGDqE+e/9Dvw195f7KeR/990T95H3LGyvuiQx1veJOcOz0TQYjL1T2MHUlvSAfv"
    "72o9VKbL8B7BXsVLpHkvBeDeG28o3fF4zWdbUbZVJfWCxwOHz9Yy92mKTknaNIQ6jxrI6NVOsFyfz83DXOX6Z6DlnQQS720TqLNW"
    "XAY+SewgPQ6K7wN2xDYDZZbE6qWNibSTbZGHve6Mft6RtKthjDpfm2+1ZmVFVuUYsboAeZe39Xn8ZTX1xVfF6ouJL7lOe0+APFTt"
    "SFnd7KOh8mwB72sxwmaTl724H+fvl/dwz5Z+G6Qfy8BLvYhxBuxUAfURNeCzTm5WtODJE5SO4t+13s0CvqF8T90q5Qy+++ynQu4l"
    "X/Z9S/OpAal7mSt97bhX9/s+AVJHkwCM0O69S57HoV2V/nSET7um0ZNyIXBWdsypHUGfIc2n5ki/8kbCnfvRT5XtX/LmxKfoL+tT"
    "+DmWqZD+CSL3HM5nTVLhCemvjzUHrj1f9zMv5gSzfDmP51Qgm4ZSa71yOU+XSbpM+ZR9qKxplfiWPJI1RvlP+7byuzTdP1mfr6Yf"
    "1Paf9vFRpdJ/1dog+T+e3wva+5zjo85j4Bt3+HU06jp4txL1saTjYc1vZms/M96beb+uN1fma5X+HJD5pa9o1FJnDiyzxaP8Zfjj"
    "BC/D8ZdredaHh0WgwUWxRm9HZF+ad7CtH39SHw0v0jT87Bblk/d74OZFsTrJQxPfuKf1393D/2+e5t8t0uiNPUH5jZx+gsJ17oD7"
    "hZl372nKD38RYK8IvG92S39dPm/z0mlKp0I/lIsuUn4d0r5hv0C9Ua6Q9jKpvwOf3+L9RePVTc2+jrwO71/IkrpNvOdzjsa1j8m+"
    "N3phaZchvUkZbHtiiRspk/f+jD2SrlD+AOThK4GTDMUT5VK/u/U00dV3N5TWdfb461fdXLwonirMjqUKcuQ+SEn/AaF1A6SFnM8f"
    "6fn0536jnnvwSedlSzkp4XY1K1su9/cifWbi/S6Uq17pkvf19dqk6ez3vWP7eGQpY0h/Y1HXp8ukXJAjaUWS5ftsIszL98Sf9B/M"
    "1/ew9tWP/BmdP0fnZ192TNmT5vq5zb5cnCogjvDbIr/H+8neibXJ+euMt3mdkNkCel58fs/n8Ssq+nks+vVRJ5mt8eXJvGuANi4x"
    "nzJnaTha6VROQd/GL3KCE8B7TkSYmnByRFUafPaBD+3XUE75NfHMQCXmmvjmKuC4q6S9fZPEJReM6dOh5PKuC/rGDtL3B1C+/ygp"
    "JD/OPIPi9QHpk2RJ26xcD+LtUHXSq+rXxUje/8kTMxGGxKmZSDXgbjHCEgTeY9t39kko/l3SX8CQBdkjHN3indAEeB+XknIQz58L"
    "6fedSu8Ru6St+/wvlT6yZ4AdkHKebyt6f7SyR5P2pVJtXp2x+XDdIw2OL4MRl25PKlhR9o7XpQ6WdIhnEnevU7JZEe01mLejkv5I"
    "P23JQ1Vh/u5Jarso+BLqrn1d7Z1JX5+WMoLaX4E22N+vU/Yx+uGGtKyeo/UBXJeOy91Iy3p1h8uXt7qRexF/cn2/3YQ8Vgx4uUjb"
    "Xi3A5LEjyu+4orpZ2ohKIGM9xrGDh6vCOudr/Ek8yjOt9Cslny7P7wtla6LN6T95/sRSsiVtkTFNr9h3me8TBfs8l0i/kt0/eEvi"
    "kTtHU59OHWm8zwYe3qD08T2kY1Ge81Gw/bSW1SNyvpv77Eu+/pq671IpJ7R6r2F9Q9X+2SHpZyfnd8VopbcVNXNdAzhG8C4A4sLY"
    "Bq8H/fD1npIv/7LvLA74xvAw3wcsZP/et+WW9uj9x3yf4T/PoNG/yChRvM9xug6eU+SdnjwTQLm/+zblq2vT1x/zx7SG2xSOHh1T"
    "8/onvLf0HuH7396mxp/GHPIMaxHSuGZPAl6knclUsvq7eE94yddwRD1SEeZkjf4/EXzIIaTRL4uy9/71yn95Uz3tfan06V/0dvl+"
    "C4Y865NKK9v2HHnuy78nkXHDngb8vu6Q8g2aw7uQS019XpW6aaF9h0jzJR/Qnkof0X4pRo3268D7Q/Ju8Fg6x37Fgfx4njyvQPuL"
    "qHekrGs0ONSHHJDtrHcM836HNjDDfM3B2o7JFlVOjvm8I/k3jIt9Y5z9/Iu6R1HesfMi/aDM/vN9H8v6Vnghc4U8i+7byohXgjX9"
    "ZwbSa9QZCp6DJfwrX1DCkfIHPesW0YdPeD68aICtYE/g5TRkwG6eKzkmXlY+pBrGgnbSSVO3ofH9KM1XkOdvledDAftC+Rjo85JS"
    "d+ifZZTzHNW6D+r6YlMhr09zu25R97cRf5HPfe8WyW9leN5GXIN816xyLMlfX0ZeZcfOoTvTGzBx6p6ax0FfFmRC4IHII3HMj7H/"
    "4ndI/36GPozhSMIh3vsN/YeiCYc8Nr9tUCPnMyH5dOpswkbi8Mdah2bVqDWV8mu74gl/ov2SCCshjctzIqn0q5293XmxFidX3OcY"
    "PNc2BW0IcWCB7EdIzvlc6RsQkniD/WYb0kYT1+sWo99g0jtyc5+Nc4eF+SuTugXFD14FmbSMujd7qhtUut4GS9NPjP0lYfXzjo/c"
    "KLqXFCjfphqjzZuzVtnPlVwKHo/jiqizav/V2dvtt/HnmxUfZMo1FNvKTPDwyEN/qqiWOUajX2Gp62rlWSv3QvSrPMZ+Te/r12jd"
    "r4Dul/TzoF1Z+rGqs7TqLEArz2K5Ze2tXuNNSvaSZ4iirVJWIw3K02fqsulPFVH2NJ5ZYBrX4NrOXslHyPNCMZWeRF72wUQ9ZTF5"
    "j4zH+z6ZLy9V5wSjiUeDqQbFUwCuKkBLftfb+1KevhtD8iW6ro95VlVcA5xdE2TbudFKkXvNKkHbEPvBPuUVrHKYdyX68jra+fCX"
    "bqQAtOFvXyq/SRGd7fp4hLI3ecsKwrlISP0j750n7crRtply0LOZN/X7L5F/7ZbwWif9JCV/bKt4xQalR5cwG+v3HylPtXrP3qTg"
    "yaQODTJOtqRByofO91e1gBfoZ9yFvuZ+5d2BG1UfSD+kTlzTcjkmPR7C7rU3Klsd+cssPYccx5W/0roF6VMtti0AfGUpfgprCLzP"
    "7z40Kl6eY7lyiRuZuEHZbjmWz65X/ScsXnyzsunTL6xNlhFdVYifX9lvO/f90n2e9M7VQt5VG7KVv6B/bpx3jv77l4qHx9i2jdd1"
    "52tfz0r0YTbCZQiL9fzyWwn00xnYToneE76NpSqiv9cQ03Yc1A96uoNt/nGpPG8o8RrtHHliAeWDbaSp1CH6fuB3IN9+yH68Oydb"
    "zDYK9F1ffHf9MlVHtn2REzaSnVwrriffzeK79hh997Z9eZMaz4sYTxXmKg/zT52gEa93HeohdX2rf6XOzvGetmgo2emvezPmhz5d"
    "1J8AF23jWh7RdS5DnZNRZzbqfIryit0PL/SBWKrLYV535Ax4NwPvriGvw7M6Oi2OMdhIX+jzL1H5vY9t/6Hb4l0n5WhrK9qZfqcb"
    "WYe1uBvhcYRDCB8h8E6PHdOE/OaHf2bi5wPg5o+6LvpuFjRSBy66fDjYjra/o9dpuNQzK1zFe8P5vhRw/XavGg9txbkanrI1PPnj"
    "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"
    "kR5/0yVGf6XTjL1uVt7qzXRFUrV+ee+m1nDj06BVzsjFMlO9waZxz+xxWH/sRUJDRbLLqE/ICY/sbgGd1eJG3NuFHqdsj/OB7+NN"
    "HS5jmVrujeDVzqZs//nKplPcygzWmaYF+VgGY79pEepY67PvK6XvI34kLTire8qNs3J1+OYv9sZcMO4jziq/0joFc22GjJdylKkP"
    "da80Frlh58acaTVjTCFPi229TPZUNYda/AswdsQ2NUs9I9ulLv9brn2os+ABpU51I+nlfjj9XL4svdC9SPMPsabFLvkqy2Y9ZhJz"
    "+flomrr05Zi/awu0ZMQ+Wfr+aN33MfR9LfvF6vbZ/zGrXbBMLbt9WRzX4J9kvWMMBX5n4Vmccd7t9upaXFt2d9QCj4X7aK3VHbXt"
    "9tBwqz1an2wLMU+D/6QMHmfmwTJI+9rtqn3ZXk0cQ8tL2rfdv1LbyXKsfA9j6WrsBXt1e39Tt7fUT7d5zF5L3PXC2hPU0w7q6eh6"
    "OrqeTrvsC1I/XFtOu6qno+uJZ4yjw7rVyvvuaL3TXo0jWos62w7qaet6Yi025J/dvloLulWZqOvPZHK/KqlLBeqyT9bDs3LcO6PE"
    "zRM54uNfWfby/x/KTjtp+o38ucRe+c0/qbL/gPqRdMqrFJ/lWqSfhvG7KR92Frmk4SJN9dFw07PhsqYFxneZRtcnUdIXEfuLdaJf"
    "u9TJblsWwXXMWfiFOuFe1cluq47jmnWynIVYjxbKuKu320L1zsJQrbUwyv2f/ChjdZC+i4GelnZlLNP9A/1/O6Dq9HvUh7bdZahn"
    "Fc7hpgU5NdeX+cF8jNAeG/x1YR3Dev11iaNeXKNoM3yV+B8Qn4L7GbFZBe8vF/l8YE9lutmzKDNtyiSspszxX8P+aaUzXeXp51ot"
    "Y4HYb/9Tx/c6RNshM+5YucZTZiwRxrkbouU80eQp7jyJE9bhvqu/K9P+tH9jHASsPYy/hrXvWInzvH/gC/Lech1rYpvEhZiRjyVP"
    "8uq5Tjae4hnOTzzScOHGMlfoE+dkoZkiTp1f3tixJJI82SUtRf4Y/AV4gg7QVh0ueQTmGfAJTM/5HEliPiejvoMySExjTYvFNC1G"
    "3w7sma5q77QaA7Ie0gdc7bMJfEvffI7F0ASF4/icc4O/xVCyps32Sn8L+iPstLikMUziJNAe0wmD7026z+F9GHws90K2CeV5tLFY"
    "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"
    "0LSjD4t+fX7mbPJtiTluILyI9hET3wNtqrbuIoZFZs8k2uFsJr0sHjdR2R/2QT7rx3k7zpPQrlWpuyDPzgV9u5n22ist1J9ttbVY"
    "YYPcPdUYxjhhOvf81uk01mEZ7qvNNWLTT1myAPxFITEAQPur0f47xYeEa4bIy5sKU62Cf/8xfUjwT89q3NXqqF/XFi+G+vHfaYdK"
    "eVJ8sO9nm7dJOvufsjf3lU5QWBCbWt7OjrkqxpJBu4aM75J/WZmn98C/pes9gX4MCRXXY7Tm/zamLOeSqZqnRzptSJg22u71LJTH"
    "uKIstwznRl2O799PnI2N91c7FfYztK9HH98l/VRmd5bTt2rt/eOcMnutNz6iZRKxm1or2BxN8n/rNB5Vm6w11U2CKbA/gHMEvEIY"
    "7Xg9xutqpF1X4kbb4ploAsf351w1iWP2n0HHpu8Hz4vz3HfcaO33lU3j87jvRL7j38n6pITnJL1dGNd1TevQll1oy4XpBpzn4JiH"
    "4zDq/9XTac+sdPgXnq/iSBDnpBp9k/fZ0GDfuf//7l/xvPS0pGAKNqPsmI4vFn0QYwlztSk/6R0/XXxVMov+LSl+4X88RP77Ls/F"
    "eeIhJdcX9NzlbcQ/3Iuj8TPaSyp7vgJZJ1OZkVrPmvR1K5Cbrj+k1s4D51Dex/cPKRpxQ9wRfCzwQZmN4IF2HVJzOIx04rzeA76z"
    "CN/jHNmE65Fa9rwb1wWmsoXbiOsteUoOopzvQTYvwHjYCLowB2XeuEbhfNyP72wEX0tbC8qoRyR+caoV46v7Ye7JcZwh7S6uOUvw"
    "T8uUDoPlxFDOYpTzq6q3JHbXI2f/ce8tvUN7f2P1pWtPTXqHv9GnaHyTwoeLoU4znLe8mSZlrT7wqy9hDFyZ/k/SEVyPwvUWwRh7"
    "CWvFlemf0c+NY7hpHPjSteJLSL9Q0pRXJyTLn8TzCsz9B/l+VUqe9U1Iyn6chbZ7IpL0bsN/25gj1ZhXsy5X++PEA/+N3Z+uNdqE"
    "jyE+FG3pVk9Q7bUK75HXaJ5GG+lUhv0U7qGMuM67vjzpjZ+ubOlZBvF1mpC/C3kXP4U55ZBePwF6/ct9x55Dxr37CnpXgTbcKWkb"
    "Je+X52MeE+X+G8ptAm3fGFP+mg/jv+Jo9z+tRp2a7trDtDht+tHOV2FsfA1t/GZV0qtH/a6lLIs2q8P1P+H6mTD3qbq8xbjmXLdx"
    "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"
    "Xf57Mz/UM4TXrhf9gMbnsDZ3KC/fY3K1J0XvuCWgjFGdPUdVOfrZb5j+emQue+TalSaXPOEk78g8DlFzlpB/HHpH8zykv1Zmx38s"
    "NvLc14W/7lKUnb5KvPW0TF3jahmixtB50P6GqsJCh/w5236Oa+Kt81lfjv2Qll4h8KyXnA+EZd2Y5j8/ZJ65JHwG6yLxncypw3ca"
    "/pLve/uL+J95eIS5Tek3kcwUfop33kO+6TxTJ1rkJ/QxS+wLjBHWtcdikntnLeN+/X817w55L9oUWKvrsilSY6FEeD4ishVkbCct"
    "sJxM2baCn422kke9SWrB06df+GX8T4hP/Y5g7Ij+z/32yrhuQu811pn+oI6n2UZ/WcI/TeumSsDNs2gv5rw1aT2RzDno01nk4xxD"
    "FwjjZJlT+gSvlBzywPs5OdEDTOSN4js//vaEDoQ8LWFzjC6YPuKtuPY2r9FX353Yt5bWW06jjrhubqGhETx5pa60JvShN3RE8D9n"
    "asgDRxuNf+9S4kmeY9dyRqIjrxKFbkX+krqlpKHNHzbP0cbC9SYNYc2pN63u0u7IE6W75fejmj70TuwN7n8Hcu4DY+M8tbz3lEP6"
    "DMD6Psez7n6eCdhjzAnF+zZoEetvUg9ay3Oggnd7ZYmu0zCuRzH1lplf+sdmbqZIDV3Na1YLf6J5Zfax65CukUs8TZi6nHGpA5vT"
    "tdaNHpf1HV7pJj3JA0+7wV8UyyG+ppz1/hHD/79u/MY/L/qr9ZIncy7lEdauFnmpgzaKgwlT9/NoeJi/ietO/VJYg6I1LXkyfcfp"
    "PSBz563ybU/HlUmtV/KtmYKW+1zWnNK21alf1HshrE3xx09OnO2hPPp3Zo5oI2Bt3RpdQ1hgOWxy0NngD/4aZzfnhHQgvE+eZP7b"
    "WlcLHqKBtdNi+R2iV0gYHerct6ljEx2Y2O64h/6Gc5Nd71u5dao6g72ffZj4XA77TXg9/s4j4zr0afZciasuVXtdIyIbW93+zi9w"
    "frv9UK79Hf5H5mp+vSoDnPW6x+s4HEvu/2TtseX+/zC8suhmzDzF8n3BRW9pnD0VdIw4/0/vaLyhHqbJ7NNpskdvDOqMHkLsy4X1"
    "fvL7Yh8oJQ19DMzYpmNs4Xzz+t1v63cwvhH7WGLRGQ/ZiLEcPDw2WmPg/ONhnh3WwUlp1ZA0frUpkweM7ck7Pw14qdNknGDK6Jp/"
    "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"
    "Jv5fZvb2raCh4/ETlDcLhbKXNnFsGfpgtfsJw8sljB+ZE+s9kJCcaDuC6oo8GlamKwh99aq9Htlr1tDAe56j/8FbZn5qMqz/0hWM"
    "hHEcmQk/AurUBRaxoWtYZF+bdRJ/YOAf4QhjNMi/VHnd+t25gfe0rcK7nzsykWvJyk3A7IT8PujbhWxzOut5LxafTp5FCZxFMa/4"
    "DM8g8jr3HtE2HKlb6ICmix/7cqkTMkXyV3UBp3aP2JpX3UYep8orjsTSefVx+go7+wLeJ634qPwvMOfmqLUQshvOg7jIoNofYgf9"
    "aHMPjVin0y9Lw5MiPJlunIndD9neQ0/xbCdMYhfp0DwN6Tb1MqC/5QTGI/I+8xzJmdkdUL91KvgE1jGZydpEwouvKJ8lfCDuXzEQ"
    "xL4/IM+Etsg7taxYzmCvvhIZDFqdhZDnl1MmWG9jLK86fSXb0Os16OsqiVm21p+N32Cgkpfie0Riy/dK/5fp/IYRvic+xBoS3fHY"
    "UKHBQ/+8B2Yz+Y/4fk5k9YuJa8+FcbCbuEcxR2HMK/04xHbn7cJcAWdy6/yEma+lpw8+BL4K89WF+XrgKdp1qtHuHqEJE/FHCZOT"
    "Zd/hsVHS20n4zxxLEcbxAd43pHaGmT/MyRqMHYxb8tO0p+L7w/h2TO6Wx2kD59xxrBgD9aO7IC8BhmA7+qkxcDN2hjqr/2S9ynr6"
    "US0Q/XBsBvPuXlKS+BbQ4E9r29+0DzvabzPM3XMHnqvH75LI1oXS3fg/5jjMd1H3vOhkdX6pH7N/nImLGgulp01bjuk2tk85YttJ"
    "Nxbqfi7P8BwrME+rwNR3WOPoRgMr88t8kTbP7+t6m7RzVNEX7/tdsq5dpl3HYV27c/WYnovxucN4PmTyZd7p6TnZQTnOjOk68/x2"
    "k2OSa1S59vVhbCr6+BfAex364Dl3iq6xFSUNqHELDWdzTwK/iFcRtyMS+hhOwfMfI98D/KG+fR7o405Ln9fnyHm9xeigJtZ69WH9"
    "zI+v9lu41/bicxCfw/jUjfkt4zm9Ts9L7c4qo4u3vGKQqgcfjE8MH+7N+WYtOA8mV+e0iLdP8oRFdFyQzMOz/w9lbwIf0/X+j99Z"
    "sohgspFG1Iw1tbQTW1NLDdJSVAexFK3YWrVUbOWjWpNVLGkjiz0yKEW1DVJStQShqlQQ1H7njiskFKW0tvk973POTdJ++v3+v/95"
    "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"
    "66O1gJ/vMFT9BuRvrXdW5DPYW95YS2PR2058jt4gG0xdZO160b9c90UsYYnjdPjSHMYcyLngKX8wQ7E8o+Q1U7H4UwqiFEbJQimC"
    "0kuU2lHqROk1Sm9SGkDpHUpjKE2kNJ3SbEqJlOZTWkRpKaVcSuspfU0pn9IPlPZTOkLpJKXzlKJXKZbXf1AsfSgN/gGxDSRJckji"
    "RyNNMrIzmp/slk277Ssusj/I4yOxJc5Bq69Eo8/xumS8TnOdUjilCEptKNko9aY0mNJoSkVEn+Lo+AmleZSyKXX/hOpGctNbzxTL"
    "MEr5GxRLS0pF4qil3ZR04s1e0r//YqtdsUj/x190xBWLMeL/nh+/kqZXLJ8uVv72zGffK/9jGcMe/3f5Q/6X/BcfVeY/SudHH/39"
    "+ZJH/12ejveEVE10E36LrT4zWoyo+dvOvtWWPVc00efz++Pi2q4bdWNt9uhVrVIv1Pyi4OJ/nr9xWk49d3JJ897bq+2eveVTn5YF"
    "pYvq7U0fbdpR73dz3rgek7+/d7nLnqRPSs6HlV+9NLHvdyX3f0w+lThw6YSgwg3jR8/6a+TTmz+Nmf/WMF3wuQneo0Z1qvXojxq+"
    "aYfNH3Z41/RB76tdYk9Pmfz+mhNXDR27lxh7PU2ucXL8d37rHm34ru2EpVu7nvnphwu2v3Ztdk/4tdX0YVdeO17jzMW3O534arP1"
    "XJP20uW+jr5nD9ceUbz3u/v5loZF2wYuy955vNa63QWrCvQRvqlew7ee8z/U6Eb1LXNnT3opoPfYwV/VG7GvU8v3tqd3ufiR9+QL"
    "ul3mk0ubmU7fnpe8ZXL977Z7r7u6N7d1ScH1NT/5zGzzl1Trsw3VFocuren6oca4OS07TfRdMmH0It2wUdfu9x0/fuSICeG/Wsck"
    "95FG/n4r23vCx+t0dffd900YVFTrj0Pn8sbYb+wILCvYs2B26vdPrtS7NPKNludD7s0+tXBM75LHg0dsffOXvt+1nybtWqtYfyjp"
    "su5Kz7PZv3aaWHTii8f3z5wad+ODbk/Ofdjm9dT3vy4uiD0/taUxWq1naD28t9+mn2bXuNRxspd9Uxd9U5Op+p4Us/9Pjb8bO2hb"
    "8iRztZL3vs+9OuKXmn9dfnfpT+deaLC0OC9/w9kf63Ta9nZ8jfwXOwzbvePrCTsLzYkFt7Zv27vcX9luWH5yy7RXup8u+3bGyZyQ"
    "JheMibUvTg2sPsqd1GF01qvjJtbYMGTcrOrHa17N8VTLbPoNrWWrfD6Jzqx15+Ra37ljf9c9/2y/9wfvDBr58Of3xzgmt5vwXKn3"
    "+A8/qlvyTG5+at6QWedNR3teen/Sle//+uv2ns+67dlR5/RnebHX154582nmidVF+3+N6vf7lbfuvv/DifcH7Vp/yfu7zr3abe1x"
    "vnmNX3vX9fv2QU9Du9hZxi4HbsdeGXDl/Q23P/sw8j97Pnh94bYRP4clvrfLeXJS43bK2H7ZM/yPGrpX/+H72voGLzXxGrCnw86D"
    "EdV3b80Ykt/cOG7bsC89Z/dHHi/+bsGqcy3qfXN5aN7+0Sua/D7q5sq146b7ZU7Ub/SutrJzu5rlye/7TAkaJHkl9NybHTyrQPmm"
    "+ZaPo+pu91/x2cmMGntOqztuX5xtuXKhesnJUyldlZK7f267NPbDxPP1j9XeEz+0yfcPXDPyJs3oviP02hDf1LhxtTxHOni/N6y6"
    "LsCzasznH3wz8s9TnvEjXjs+ofZMxc/528kaZ2MSjX32bzO8MqLJ+18+rB1b/Gb3D964MOPDV3uOO/HNxSFnzr1X/YrtTodfX+7/"
    "za6NB1f9cHnO8a3db3i+s4b/vnv3/P07j1gzt/Vfvza/kVe74p2Z3mePvTDocsze9881fHHWe9sKeo4o0tcd+05W80nNXt5TPX/1"
    "Z/4H6l7xGpJ2W9/y9WTF8pmgUflT5X+lNcOGVF6/+r5smT327/l0B/jz1cUxnI55Q/6eJ4oSyUBSD0pXfN1/f37Jv9C4PxVLACUz"
    "JSulrpT6URpD6SNKqZSWUdpMaR+lU5SuUnpAyecvWicptaT0KqWVlNZRerxVsWykY9uvFcu3f/33O20zP9Hp/nHNsXMhYvb87VdY"
    "p7/e8M98dx7p/7nOOF5ab/T+50tcfwD36e+/slbevv+8Nrx3tWr/vLZnaaDfP6/NjmxcfwF/Wm8Ys6hzL0Nk6KGHn84/e/P9L6bF"
    "Hb7Ub/rmmi9+duOdsnrXnqXvalryRk+fekYfnxPNrjdK2NBtS8T1uVtmvLs3+eG3/caZrx5bMXzmqqYjmte9cOvS7pw3404sGZgY"
    "Ur3H8zdXXD3c9ny9fveNMzZ7X038S//Kry8OGuJ8Y+TN58q/eLVrrXV5Q8a3vJ7kO3REeNTCgcf80t+Nk3r2yBx7s9fqdyzpjq+i"
    "jzfKn/D1+SF1EvL7jb5UfOPsknq3TRN++q7dvHreh3fbIopfXXLyzwtn+zy7O+wV56JRm9PWvFvYs2Ti4m9qLL2U9v7LD29cj+z0"
    "tHefd6fUPda4zdatpTvuT78zte3RQwfuP53d/pVeq17MPHHg4V3HibHVSu9NG/3bugW6q6dSs0qnnm468MH0RcOu9Gla//uotbMt"
    "umMNS1xfZZwo6zRluDr8qX6meZVzF+vyyjZMHvDO5xeigz+5/W1BQdcVtpVRl9/cmZYTkp9f1jPfPMR0p92WH38ZO/HztqtmTw/5"
    "wDXGq2yxX7VGjWxDIsr8dEPvFvttkH90bLsRNCd+fIc+u95o1mR+p/oPL7/y8GLrUffWvXx556zSxB3fdhn06PIvXq3/E99dv+Pr"
    "i7c2DZr0wk/hjR/84lX43qOYwLyd0dEx27NXTSuZuK4g2JS7PfvVtYnp1Tc6DhreMLSpZx360YV2t1ov2HTDqW8RmxHwVloL5cRH"
    "uzepqxtlPn9p2bPf339yJ+73ew/vnm16vNbnis+Xzv1zb5cveanttFu739y2eNmYFxeFq0+/2K1/XOzq1nbkjLfl7XkvTWgWs7JV"
    "YdP9Y7pUb2PoOvLCjfYP6iVtal/0/uUNXs2qdft804mIjJJvC0M+9/r45XnTO9Qb3v1nv4gdG39+YdcPX8XI9S67MtwXa5T9sXF0"
    "7fih+d0nq9PjnxtobtDli9djrD867oaPmXthrTFiy4Nh+z6O/3rIRfcarzo5E+dGLdb9VdDnj59X1DOYfAb8kPX9O+cSZn33do8u"
    "Z/ePiJzZ1rXKubuw5exWRwdP6tKw9dG3xyq+Pd76PSlxzcsBD16ZUG1T/nOvrEj4dXMdS81O1aJ8tmZHl+zI+D7f+M7Ie7p+/lFe"
    "bz75avps3x3deg5p/HRAudox4vUDB1M/PpqyIObLCzX3Z0yLGKBE1rk7JKJps1+6pHWtPfqDay+sf+5amzFrO84e1fZJi3o/HXjF"
    "M2vt9290aL6sXf6SGmbdvXmjw/c16tCtU9fGHeYt/WBI/QZ+YT9veOebY+M/nnbVt2PzvrVH1i/2ra8fo8S5dtji3mjUcmK7tit2"
    "Hv6lQL50+kS77OZHVjQYdWFBwpqidVc/fTdrzNMWCUm9IrfPv3bs615DL+Q0bvuHfl6yf8wrWRvXnLyV3mbah01+eWnh4sxlYf7v"
    "Dfhg3NTdy77bf6Ntw1559hc/+93hVTAx2+f5pu3y993wGrj/043+j6eu/eKPeY7gxmFtF2Y3LnPtOvb1qs/9Nu2Meffe2JO7W53/"
    "rlfde/fbHfnqm4y/Ir5tJ6/bsWLDt2/tOll9RKO0V+xr3n3u4eb1J3dNLr224nru6o9D2sk3T5TeTXx86kB991tvKT9e6f3W3sK6"
    "H/6uum8Mv9LnN4/964EvL8x2btyxKWz8jJ+7rnB+nZg56+OIo688arN265YzJ90Dm00y7uo7NHHU7A/fGxa/c/0HyYNHNfy2bHPG"
    "ey0fJyz96ZOXv9p67JHvvOi+Q5dd6X9kzfXSM3ebNGvR8qXjffZuHXUm7qOfvvnq278Wmnf7vjG8VY33F989NTy3fnjR3L0Hpu/f"
    "lRoV3KT+J3U6d1y+MvzH468umPNxxsHls38fO2v27Zt/fjnn2cyMg08fntt948apbZlr/5S/2lvr1XbjXWElR/u0WjXvzbfj7FHv"
    "HOnj9nhtzZo4Iqp8+XcLP+zd9mm+x+ft+vs+LefUuZIeTOzXZdIpa+ju24NCG05u0GtQm4l5jZbsC4kyG3/4ft4Pgws+CP64nhqz"
    "+uuvnf3nRoy6ZKy7pt7Yk2MX2c+mvfE4suSDKcpLcpuWzUYsbvH43sPLj1/tPPSHjx7u+33tl7Vu61aUbohc+1p15+G3T7uqD317"
    "T621rRe2GOV9eLVq7V6Yv+hH61lX2PFmC+Laq87wMyPi5ekv357se3TXgS0NV5cXKds/dOkjt7Ty+1CvmPqYBiydF3Gm9L3+QS/0"
    "iTqYsmHV/Cn98/f4dD5v0zV/6+SOOtdObfxxR5u23kWxPVe+X3ggZu7COi+81+7Q1rxbrs01T584sfmnwdNqtd2TuvinoQcjzzXw"
    "iu1XtLTm2oEBk/N8Btfsu+lJ2o/vPJ3bfZVXaPfZaS+c+NRvcdJ7Aav9FiUUF0z+5MXsni1f/GDT0aahH503PS5NzO104nzoh0ue"
    "lv2S77X16bQEOSzx2Vf7DrriJjVs8mhu7n73eefekMUPEn4+cnvB8uBqV+ovyHzHc6vvrxNeG7di4rKwTz/pdD039dGKEW7zhDaJ"
    "fUoH3Vi3+O5C59SyOS/+5XPrjebDo3f8dvujogd9iy9k9e7bcsH57//8qPbAsq2OqPLk7JZzvmy+s37CLz/0eG36t3kj7we2P2qZ"
    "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"
    "IBGQNsgfYvQPQmgCSjD/SIz+QahKAEJmwucY/VsDAkZPWIj+8zKCcECKIL+A0b8JIODjCVMw+vcHdBHk32H07wQI+FlCEBoToMYb"
    "A+gKyG9j9G8IiBZCQYAFResfCUgCvO/H6B8OCJyHhCAsJ0Ct121AqiC/itG/OSBwThA+wOg/GJAsyH/A6N8NEPDbhCCUJ0C1lwDo"
    "Ksj/xOgfVYcazL8bo39vQEAPhC8x+ketKZATlgJElY8EBPRM+AWjfzNAYJ0J72H0HwgIrAPhGEb/LoDAvAgbAaLaiwOkCfL7GP0b"
    "AaL/h/59AV0A799g9O8ACJxfhNUAUf1FAVID+Q2M/i0BAb0R5mL0HwpIHuRnMPr3AATOJ8KnAFHt3QV0DeSP/4f9d52y/4JT9j9/"
    "yv6TT9n/8Cn7rz1l/9/+h/33nbL/ilP2v3LK/u+fsv/JU/bfcsr+D/6H/fecsv+SU/b/+ZT9p5+y/9FT9t9wyv73/of9D56y/6pT"
    "9r9+yv5zTtn/9Cn77zhl/0f/w/67T9l/0Sn7/3TK/lNP2f/IKft/csr+d/6H/Q+csv+Hp+z/6yn7zzpl/x9P2X/bKfv/9T/sv/eU"
    "/Zedsv+lU/afccr+x0/Zf9Mp+//+P+x/6JT9Pz5l/5un7D/vlP3PnrL/zlP2f/JXfPXPOOtPrPUn3voTc/2Ju1CJAtIHeYGKLCGV"
    "kE5I6Uk3iFwoftdDuQhUrIcHYhFcEI3ggMgLG8QkWBAyEA2SQ3ZOQiFgfUAUGArSOZCUIDcgnr9zoSAqtIe4ALwJyO93WWDrv8sJ"
    "Y0qg0jWI7+9SaB6N5qDHcxAhyCbkDNiiItBbEBUeJRmZJRW5pSUVlSua+ktLkCXp60tSGnpGwF+ACGj9BJ2W/uLGID8g53/neMDP"
    "5d/cHMTJ09rO7h+/XICe/Hlw0HAMCMvJ3cnH1trV1RKBdLe0h/wri4DY+dqKWtq7Ir0dLRF+lvZO9h4QuI+jpY2Tux3mHQIOt0TA"
    "vZBwbx+IpaWHvaUPwtrd29XaB26J6h7u7f3PRnwwjSDc7Zy8LW093Nys3e1Q6OkK94GjS8I9hUGL1pgObD0QqA684T4QezsfUNsP"
    "6WnpBnfzQPhb2li7u3hjxKAZDwSqS0tvpI27hx0cuGzMw4t6CP7jyaf494Pz14MRKP5+oP/lQb9X+v1g/ZcH9Zbgf30Ine7/9AP9"
    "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"
    "lTrFH8FQCVw3mN/Vo+rtimxPKw+pQwAz52Bwq8cC47IKwP4Oldf4cxL5oQJ/4Uucvlggw1tqGmReJ7+TtlJkGbJ2lDtu5Jhs+n3A"
    "+GTh63uT8u7iAObHVBNKgCqeTkKQZGWmRnVogaNt1Dfs8vJhqTW1NSOeOo/ZiyAvDSSDXV7lp4ODRZ5po9SLhrBG52iFwZJJRoYj"
    "urxNR5FdNsMxkqKooqX002sOUhLALMfeMetJ/VYPJNW2fMKL9OSAI/2MbvpcmVMfnpFHR/NPkGounFZbwV21Y5SG3Idhs5X8HQQ1"
    "iDDQ1tLLtbPsRsgngTo9JMGrKWW4VjaH2VKWOlIcOZs2Dz/MT2FiiIel/eISqfd7KUXfYHKwvU0i154DKFJ/uJgt0V67/OWVr338"
    "1XO//eq56e9+9suvfuWS7nztF1967fd/QY15Vm5448rXvvHqJ15mrfuGQnfrf/fFqTvf+Dq94dXPfOrVly8WRNDtXzuPzoXqn5pC"
    "rbObv2VV5O1isJCZFy/+7uVvvvrJK9+d+AL51RIItFcmLvA7VJjsIXpl4tMVvCFwQ7yRhi1u6O7VX/ulV3/ts3KPiH6dFnH0srJQ"
    "mJjO137+F1795OTKV//o7/79VysLS1HRM3X33Y99iu6syvG1yS++OvdLBVHZE0hkA9S46YYswVO9bVmCQg4frDvciiG5wvmEnHq+"
    "v/b+z+9j3d7gqOHCBzXPTtVRUDJI5VYttESWemeaJAuMUKuV2fmWa7PX502rFys7NqGgSEi7r/yhh7JyULv4pEST86zhra2lArup"
    "1ycXtL9+ucDu+IMFg/bNBIP2Ist5iRLObCIRmGKaOmuS8sQpu3RhdbvMeLNL8QVyyMYMpAzZxJ0iOQMnh9vEDKuTaW5msKZDMbcf"
    "KtHimZCMNjYZqag7we1PkVYy7Q5lGrSKbJyH1HJcVOnmRP7mKTVjhiP6i1tZlljEgDmPir0Em06lOgrbBRmkN2I8hvGUOWmDMXne"
    "OH86W8mj9ir3Ihsm+ZsMsmlIzk+MR9PpAidlPlqOkbKe62rEKj93KEmHKRQ9Ekpb10/VePLXtbbrOtt1ff6aagvrmqoGDBJKLaL8"
    "p9ceOEjX+AKQkwSKSuumnq7VEKPSxzVrd76gtw2oby69Z38lJX1NbV1VfU/n6Y1PfqbuwOb6+2tYnzXqD/IzmyN2TdgfJLF20F97"
    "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"
    "p4LZJF9VpGcldtviGS5hBa4oL/IHCbj8s3OJMNVc0ZNhl/l5KQ9VwAE1FsTOmSsPuaJWJQ/nDTl5b4SqhYsOI5GxuuKiqz5NFcUR"
    "BM9gmRY+O4ejPKwzObiyVx7nU0DU0nsulM9QLz+t4+sQXBVHDdHXnrEOjclE0snsWMSsj9XjDmw8lfdVaTJWgjXYufy3D7tt58E2"
    "qIP0reMDGvQnd0j0hoxMSi6MdDBl7p+tkFWYFcaukgKdXSVa4X5aMbFh62yINXk5h/nJWo4wt3Sod7EH1AYq2PajHNs2ccvmi3BI"
    "OV28d1ajukDz9Q341UFOciKtvtELJVqfeWgzttHyUtORsJ5SH/bhWtYXGJcnEmvmLkWYhjSpjgOxNo1r/jDLcNw3M+tXOUK3X1Xd"
    "PMU2Eg2FwgkpUrLEUOtRRxCwRos6KFqDcR7EimbG5dTbbql/zAf4Lk9HNBwjL+Wfyx4NPvEb2zekHdX4hruOJG5Zh+mWmGeEUw1q"
    "fsHBPCpDariAWuLikO+bDJufnCyxTr22siSftG6ewyEHdVA9YhUE62Ac8+RG2zcpqBrp6yk0a3vK33NLqtM6SLAnqbHFLAIJ1bQ/"
    "9pic12PTth/0QM/lsc3DVk/a/l0Ms4WSdkeka/2or7+rp/2YfIgzZP9UFR8SxZ+nrDDwTb4KQyB2qSvIY8p8Y16ai5OatEfKt2nb"
    "ijJhYVHR/mn//t376e+p/bv2799lnVLcVGOd59uktuRZ3w5t8uSoeyx/Gr4X1SSDdJJamqYFPzIQ9NTU7q87cPDp+ve0tLZ52zve"
    "ueORRx55+85HSh/ZbR0EpHbwWIfaaE8MPj7+uPb444+/7XFde+yJpvf/RICPzDNCuZFoXAunqC+GA4J26Du0ry8M0582fGnoJa38"
    "kN//k+UP73rHLnq9tsva/66VPPqotp3UW9/61pLtDz1SrpVuy/ssMBIMhUe1DRqPam97u/apf/PpL7z87enfb+nrDNSlxj+m7Vn5"
    "7N989tY/K3fbff5DPYf/Rf40+Xtsu6ZtW9728KOPbd+mPVSiadvNVfma5u15wevVAo+UP6ptw+ZK22cmdac3HNRr97PeQRIQa2ob"
    "PPsb6mr0pzz1Hk+lppU+UfUeb9/z2q63b9++/R3b9//Lv2yjFz6sbfz7F9vf0q7/+39q2lu+Q9r1mvboWaKT1I+SKlWmtx0j/e5N"
    "nNkG8it+jC82O2vPZoaCrr0V9sz7d+F+Gz6xZpp9O6mfqqYOdrV0MpprZK+dcushNm9+ixLmf5xUjZg3pbvmmv2epwvtYNjJtPMW"
    "Us8U6e0gdUjHhWkvaQSpCuFPoLg9tvDs5Av7KZi2cB0uCvfgtvMvT9jeGwnGTtQejBeY+RDeJ++koLyeeHsYz+znKNrtfdRmjv8u"
    "ittyKglFUI0VP/y8jC+KjgdMU+zzSF9B/GiPl5rZw9T7vM3vDyP/vMTHD/JBkoHUyHCKL/LveozUV0OyCYNaFFtcq/MnyW8jBX7T"
    "t8pf9gMrC/04bfejmSbbrPdsyFZirrTwPergwwJ3d+vF7n7eFu5HOdyWrY3pr/KhHMNJPuY8erAgnPKObZ7jW/n9/nFhO//TykdI"
    "6zquJTxvPK23NU/8sGnNf79v+idrjDTXqHbBfF4i4bGOKbPscb7+pu0UyEJ/+RAz+bL4H/GuSjzZLH34/iU+6Mzmt7+wXf932/X/"
    "yNvZ9ha8zLz/caQD4nIb15kTUM1FSsK9ebUk9t+1ZXrKOaXFeSNlZgHWe4TLkQyq28qQdTi72RLGKKuP1nqsWLfVG5zy1FF0o6ZG"
    "2Lc9bQtrN65fT13EGeXQP6B1+Ift8FFhHbfNln9YPWY7aLZoesH+RWrbIaVmZHoKPmHM3yguOCe5+EhjdU8dr1Q24+YW2tDMeaV8"
    "lOE8Xny+GOfeKpvKCmYy8qetmueiWm4YWiSRcqN204x0/vq+hwC+0RMFN0tm7QmbrkTCxr+KPSO3HM7wLcd08JaDNSLHbjnWSa+c"
    "1Gdeui16M9+/5eCE+ttHXnF8/kpebwf0tn0qr1cKvZcv5/V06L1ks9sMvS/b9Cag91WbHucQ1vs9u95DSu9HvmDT2670ysjPD0Ov"
    "+2dvOVjv+avK3HXSu/dRpXf0qjLHeuehx376vf/rtoSV9W9eUvr/+8u3HQ9Bb+JzSu+T5/Lm1l5Seo999ba4wXoR6JV+NW/3wheV"
    "3o+R3nboZb6g9PaQ3iPQW7qs9J6AexKv0Hv/V/J617+n9L7/zfx7nZ9XepW29878htJToudDVuLv+LFXHKxKocqgdCgnlAeqHqoZ"
    "qhPKBzUIdRwqApWCykFNQJ2DugB1CeoK1CTUNNQs1DzUItQS1A2oZagVqFWoNSjtx5XaAVUKVQalQzmhPFD1UM1QnVA+qEGo41AR"
    "qBRUDmoC6hzUBahLUFegJqGmoWah5qEWoZagbkAtQ61ArUKtQWnvUGoHVClUGZQO5YTyQNVDNUN1QvmgBqGOQ0WgUlA5qAmoc1AX"
    "oC5BXYGahJqGmoWah1qEWoK6AbUMtQK1CrUGpZUptQOqFKoMSodyQnmg6qGaoTqhfFCDUMehIlApqBzUBNQ5qAtQl6CuQE1CTUPN"
    "Qs1DLUItQd2AWoZagVqFWoPS3qnUN75+2/EtUotfV/WjVS9AqvCQGVYFz9apDv2BaitK6ZoVd2SPkzmuD7/49CtS71yhexbmPkX3"
    "XNdNf0vVtxN0zwL/AbpnAfmPvpV/d3E3f6u///auVxzfJvVLJa849pMqf+wVx0eytx2/S9fNpH+J+DSx6l3K7//tXYVhuN9fyaPa"
    "QyI4aW95hKpKvrRfPFwq3ZX7++Fl+OF3iJNvwg/8wmZ1MWFd0JspTXa8VXtoedvDjz1G/nnoocfmt8nFtrfMk962t29Tftd2OUhG"
    "3fYQt51rT3Meve2o/4nC9//JY6/fP/y3SubP7MnbqdnC3NrrDGf1t28XuLf7zbj3cw89ZA48NBS5V/5m3CPnzNaxo8i9sjfj3kcf"
    "ftjsQLgCy46Fo8uOs8eWHc2k5kPLDifdTx1fFvvnXqRrUtsguXOyT9P7WW0rcnbqE8ocq16sdtL+X/o7kpCtqyHt/6d/aqnuv24M"
    "bPtnJVuu/YDyxvqyYwepRlKlpMpJlZHqJrVnfdnKe366dpHykqpbz+cPlvm2aXNchUnnmtW5x6mT/O5XHKx2Q7F82PmP33GU0zUr"
    "trews7BdeJS60/7yVxxnSX/3byn5UuT2X7zleCfdH/vdvN7sxC3Hv/2N247Kq3lZt5zk7Fq6/+4nVfikb/ChW45GkuMPfmGj3tt/"
    "My/Xrn38luNddL/9JaU39zPUDpH+LrrvOpuXiZvJbo76Cj1fzvcDGkmOH6D7u/8uLxMvf+KW4x/pvs9mt+7sLcdnyX/v+y3lZ9Y7"
    "8+lbjl66/8ereffmPnbL8QO6//lfzpurv3jLcYzM/dffzOvNUbwcIL2PfD//3uvfW3aco/vyL+Xfm6OwVdL9n3ylsK/w53R/wCbv"
    "z//qLcf36J77PabezOlbjrfT/X+6ktcro7hZovvnz+T7KOuTy47/8te3Ha02c7EP33J00X31dN7Pi79NYaH71G/m0831qVuOk3S/"
    "OpmPg8sXbjn+ie57P5bXu0rm/pzCe9WWNzSKl9+k+6gtTu/+Er2b7r3fytv1Uxp9j9JowmZ3D9n9KN2vXsnrhShs/0z3V79S2Df6"
    "Ct3PFsXBy3T/J5P5cGj03iW6X/31fDx3P07u0X1xv2qE7mu/Utiv+iTdO792W/q9rFf2W7ccHrpftvn5Ovn5Nbp/5qX8O+qpLLRy"
    "X3oinx73qGzf+qfbjnfZ8mknxcETdD/3xXxZOEPh+Bzdf/9Xbjt+gvM9teUX0Ve/bx1iu979uGqjIuTGHuKlx1W5vvb+W44r71du"
    "XXh/oZt1W7j7oT+87Xg3cfLx2xv8cPEHG/3ltF3Pws574Mab+duxW6XnF+GGc+S24426Uc8yLSXivf/jtuMc3Z+hOK2jdvhulNro"
    "UVWnro0uF7jL8Zay3XvL1Hu/85ZXHDzoNUX3sZ1vzC+ed6t0+ZNxqidt+kvNy47IM8sO/zPLG9y7XiSL3By7LeMrvYiPG5ukS+MD"
    "0mXlcRWnv/bybUc/cfEY5ZO3LTveeOJQe/iNN54exX/b//1tBw9WLb1fuRVy5/1y86nlDX2VUntY3q/C8svkD+5BrBx9c/5hN35y"
    "4bbj4z9kWG6/rNLFFVH+KFvfuuzuKLrfCTsV31BueH8INzwUpx9hOQH3Ls/W6bu96D4UUXG69g2VTyNw4+zerd0oDRTm0xzsfPp3"
    "bjuWKpcdP7942zHzyWXHQWr3Fv/ylmPsNLU5D1M79h9uO66cXXbs/vhtx9rCdxzbiYvEA9TWTnhvOX6S7p1//B3H7z5EfdO//I7j"
    "rXQ/SPe/R/fH6f4z5O7buKyez/stRNccf/pbqH7uozaQKsf1d1K9Tde7KGDNP0FtAl2/nSps37tvO9bpeop6UCHHbcdO323HLXKw"
    "tPK2o4yu77yD+kJPU5mj6w9SZLuIP0t+e0dR+C///YPr6DNF92ly5124vnr41uvOt9uKrt+HtuKN/u0scuc42os3VRfY/l58eWN9"
    "P/u/b71hN/2fU/kv9hC19Y+q/HSX8oznoc3L+A7NPtqZD9fpb6h67of9i/4r1HX8l/wDVd/Z/8r2kby/7/WX0W22Ou/CnjeWXjuL"
    "7ttRV5h/saplh6/q/m5u5p8y6kN/bIv8c+8k9VdyhfrbbfVX82OqD8/u1P4r1MP8d+Pbqr3/ofpmMjZ2S8p7OegEXaAHrAPrwSsP"
    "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"
    "ZZ8DDjnihFPOOOeSK6654Y57HnjkmRdeeeODT7741cvvZ/4MMcxPRhhljHEmmGSKaWaYZY55FlhkiWVWWGWNdTbYZIttdthlj30O"
    "OOSIY0445YxzLrjkimtuuOWOex545IlnXnjljXc++OSLX70Lf+47vvODAQYZYpifjDDKGONMMMkU08wwyxzzLLDIEsussMoa62yw"
    "yRbb7LDLHvsccMgRx5xwyhnnXHDJFdfccMsd9zzwyBPPvPDKG+988MkXv3o3/qw/3/nBAIMMMcxPRhhljHEmmGSKaWaYZY55Flhk"
    "iWVWWGWNdTbYZIttdthlj30OOOSIY0445YxzLrjkimtuuOWOex545IlnXnjljXc++OSLX70rv+8vV39+MMAgQwzzkxFGGWOcCSaZ"
    "YpoZZpljngUWWWKZFVZZY50NNtlimx122WOfAw454pgTTjnjnAsuueKaG265454HHnnimRdeeeOdDz754lfvzu//1OrPDwYYZIhx"
    "JphhlnkWWGKFNTbYYoc9DrjljnseeOSJZ1545Y13Ppn7lXmzwCJLLLPCKmuss8EWH3zyxY9f2w9Ms8Ie+1zwxDN/hO07xllgi212"
    "2GWPfQ444phzLrjl9Deec8ElV1xzwy133PPEMy+88qvf4M/1ySBDDPOTEUYZZ4ZZ5lhgkSWWWWWNdTbYYpsddtnngEOOOOGUM865"
    "5IprbrjjngceeeaFV9744JMvvn06J/jBAIMM85MRRhlngkmmmGGWOeZZZIllVlhjnQ022WaHXfY44JAjjjnljHMuuOKaG26554FH"
    "nnjhlTfe+eSLb791DvCDAQYZ4icjjDLGBJNMMc0sc8yzwBLLrLDKOhtsssUOu+yxzyFHHHPCGedccMk1N9xyxwOPPPHMK2+888EX"
    "336nLnxngEGGGGaEUcYYZ5IppplhjnkWWGSZFVZZY4NNtthmlz32OeCIY0445ZwLLrnihls++fZ7OTLAIMPMMMcy2+xywx0Pv4wf"
    "MT5DDPOTEcaYY4ElltnnkFPOOOeBJ174/GU+fzAPRhljhVPOueSGF974YPyP1gFb7HDOJdfc8sEXf/zJucQk08wyzxY77LLHPgcc"
    "csQxJ5xyxjkXXHLFNTfccsc9DzzyxDMvvPHJt6hc+MEAQwwzwijjTDDFNLPMscAiaxxzxusv4/9Zndhkj2tuueOBR77/RV055Ixz"
    "nnll9K/ezxTrbLLHPpd8i337f4uqstA="
)

# ---------------------------------------------------------------------------
# Device / protocol constants
# ---------------------------------------------------------------------------
DEFAULT_WEB = "http://192.168.72.1"

SYNC_FLAG = 0x5A
WRITE32_FLAG = 0x6A
DOWNLOAD_FLAG = 0x7A
RUN_FLAG = 0x8A

SYNC_ACK = 0xA5
WRITE32_ACK = 0xA6
DOWNLOAD_HEADER_ACK = 0xA1
DOWNLOAD_DONE_ACK = 0xA7
RUN_ACK = 0xA8

STAGE1_BASE = 0x00082000        # SRAM  (openloader)
STAGE2_BASE_MAINLINE = 0x21DF0000  # DDR   (uboot_failsafe CONFIG_TEXT_BASE)
STAGE1_CHUNK = 0x2000
STAGE2_CHUNK = 0x20000
SERIAL_CHUNK = 0x80

ZTE_VID = 0x19D2
ZTE_PID = 0x0256

HEADER_SIZE = 0x1B8
HEADER_MAGIC = b"ZX7521V1"
EXPLOIT_ADDR = 0x81FD0         # CVE-2026-40003: BootROM stack slot

FLASH_SIZE_8M = 8 * 1024 * 1024

# UZ901 V1.6 (8MB SPI NOR) layout, used for local pre-checks and warnings
PART_TABLE_8M = {
    "zloader":  (0x000000,   32 * 1024, "一级引导 (BootROM 之后的第一段代码)"),
    "nvrofs":   (0x008000,  224 * 1024, "只读 NV 校准/配置"),
    "uboot":    (0x040000,  160 * 1024, "U-Boot"),
    "imagefs":  (0x068000, 4224 * 1024, "内核 + 基带固件 (jffs2)"),
    "rootfs":   (0x488000, 3168 * 1024, "squashfs 根文件系统"),
    "userdata": (0x7A0000,  384 * 1024, "用户数据 (jffs2)"),
}
FLASHABLE_PARTS = ("rootfs", "full", "imagefs", "uboot", "nvrofs", "userdata", "custom")
PROTECTED_PARTS = ("zloader",)


class RescueError(Exception):
    """Fatal, user-facing error."""


class ProtocolError(RescueError):
    """Download protocol error."""


def _setup_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except Exception:
            pass


def log(msg=""):
    print(msg, flush=True)


def step(msg):
    log("[*] " + msg)


def ok(msg):
    log("[+] " + msg)


def warn(msg):
    log("[!] " + msg)


def fail(msg):
    log("[-] " + msg)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def md5_hex(data):
    return hashlib.md5(data).hexdigest()


def fmt_size(n):
    if n >= 1024 * 1024:
        return "%.2f MiB (%d B)" % (n / (1024.0 * 1024.0), n)
    if n >= 1024:
        return "%.1f KiB (%d B)" % (n / 1024.0, n)
    return "%d B" % n


def fmt_secs(s):
    s = int(s)
    if s >= 60:
        return "%dm%02ds" % (s // 60, s % 60)
    return "%ds" % s


# ---------------------------------------------------------------------------
# Embedded / external bootloader payloads
# ---------------------------------------------------------------------------
def _decode_embedded(zb64, name, expected_sha):
    try:
        raw = zlib.decompress(base64.b64decode(zb64))
    except Exception as e:
        raise RescueError("内嵌引导文件 %s 损坏: %s" % (name, e))
    got = sha256_hex(raw)
    if got != expected_sha:
        raise RescueError(
            "内嵌引导文件 %s 校验失败: sha256=%s，期望 %s" % (name, got, expected_sha)
        )
    return raw


def load_stage1(path=None):
    if path:
        if not os.path.isfile(path):
            raise RescueError("找不到 stage1 文件: %s" % path)
        return open(path, "rb").read()
    return _decode_embedded(_STAGE1_ZB64, STAGE1_NAME, STAGE1_SHA256)


def load_stage2(path=None):
    if path:
        if not os.path.isfile(path):
            raise RescueError("找不到 stage2 文件: %s" % path)
        return open(path, "rb").read()
    return _decode_embedded(_STAGE2_ZB64, STAGE2_NAME, STAGE2_SHA256)


# ---------------------------------------------------------------------------
# 0x1B8 bootloader header helpers (same layout as openloader/zx_ramboot)
# ---------------------------------------------------------------------------
def build_default_header(payload_size, entry_addr):
    """Build a minimal 0x1B8-byte header for a raw openloader binary."""
    hdr = bytearray(HEADER_SIZE)
    hdr[0] = 0x08          # unk
    hdr[1] = 0x00          # unk1
    hdr[2] = 0x5A          # usbdl flag
    hdr[3] = 0x00          # timeout multiplier
    hdr[4:12] = HEADER_MAGIC
    struct.pack_into("<I", hdr, 12, payload_size)
    struct.pack_into("<I", hdr, 404, 0x8A000)       # stack
    struct.pack_into("<I", hdr, 408, entry_addr)    # entry
    struct.pack_into("<H", hdr, 424, 0xC046)        # thumb nop[0]
    struct.pack_into("<H", hdr, 426, 0xC046)        # thumb nop[1]
    struct.pack_into("<I", hdr, 432, 0x82000000)    # para_start
    struct.pack_into("<I", hdr, 436, 0x82000050)    # para_end
    return bytes(hdr)


def check_header(payload):
    """Return (has_header, entry_addr) for a stage1 payload."""
    if len(payload) < HEADER_SIZE:
        return False, STAGE1_BASE
    if payload[4:12] == HEADER_MAGIC:
        entry = struct.unpack_from("<I", payload, 408)[0]
        return True, entry
    return False, STAGE1_BASE


def prepare_stage1(stage1_data, sram_addr):
    """Return (payload_with_header, entry_for_exploit)."""
    has_hdr, entry = check_header(stage1_data)
    if has_hdr:
        return stage1_data, entry
    entry = (sram_addr + HEADER_SIZE) | 1  # thumb bit
    return build_default_header(len(stage1_data), entry) + stage1_data, entry


# ---------------------------------------------------------------------------
# Transports: serial CDC (native, zero dependency) / USB bulk (pyusb, optional)
# ---------------------------------------------------------------------------
class _WinSerial:
    """Minimal Windows COM port backend using ctypes/kernel32 (no pyserial)."""

    def __init__(self, port, baud=115200):
        import ctypes
        from ctypes import wintypes as wt

        self._ct = ctypes
        self.timeout = 0.05
        self._closed = False
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._k32 = k32

        k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID, wt.DWORD, wt.DWORD, wt.HANDLE]
        k32.CreateFileW.restype = wt.HANDLE
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL
        k32.SetupComm.argtypes = [wt.HANDLE, wt.DWORD, wt.DWORD]
        k32.SetupComm.restype = wt.BOOL
        k32.GetCommState.argtypes = [wt.HANDLE, wt.LPVOID]
        k32.GetCommState.restype = wt.BOOL
        k32.SetCommState.argtypes = [wt.HANDLE, wt.LPVOID]
        k32.SetCommState.restype = wt.BOOL
        k32.SetCommTimeouts.argtypes = [wt.HANDLE, wt.LPVOID]
        k32.SetCommTimeouts.restype = wt.BOOL
        k32.PurgeComm.argtypes = [wt.HANDLE, wt.DWORD]
        k32.PurgeComm.restype = wt.BOOL
        k32.EscapeCommFunction.argtypes = [wt.HANDLE, wt.DWORD]
        k32.EscapeCommFunction.restype = wt.BOOL
        k32.ReadFile.argtypes = [wt.HANDLE, wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
        k32.ReadFile.restype = wt.BOOL
        k32.WriteFile.argtypes = [wt.HANDLE, wt.LPCVOID, wt.DWORD, ctypes.POINTER(wt.DWORD), wt.LPVOID]
        k32.WriteFile.restype = wt.BOOL

        class DCB(ctypes.Structure):
            _fields_ = [
                ("DCBlength", wt.DWORD),
                ("BaudRate", wt.DWORD),
                ("Flags", wt.DWORD),
                ("wReserved", wt.WORD),
                ("XonLim", wt.WORD),
                ("XoffLim", wt.WORD),
                ("ByteSize", wt.BYTE),
                ("Parity", wt.BYTE),
                ("StopBits", wt.BYTE),
                ("XonChar", ctypes.c_char),
                ("XoffChar", ctypes.c_char),
                ("ErrorChar", ctypes.c_char),
                ("EofChar", ctypes.c_char),
                ("EvtChar", ctypes.c_char),
                ("wReserved1", wt.WORD),
            ]

        class COMMTIMEOUTS(ctypes.Structure):
            _fields_ = [
                ("ReadIntervalTimeout", wt.DWORD),
                ("ReadTotalTimeoutMultiplier", wt.DWORD),
                ("ReadTotalTimeoutConstant", wt.DWORD),
                ("WriteTotalTimeoutMultiplier", wt.DWORD),
                ("WriteTotalTimeoutConstant", wt.DWORD),
            ]

        self._COMMTIMEOUTS = COMMTIMEOUTS

        name = port if port.startswith("\\\\.\\") else ("\\\\.\\" + port)
        GENERIC_READ = 0x80000000
        GENERIC_WRITE = 0x40000000
        OPEN_EXISTING = 3
        h = k32.CreateFileW(name, GENERIC_READ | GENERIC_WRITE, 0, None, OPEN_EXISTING, 0, None)
        invalid = ctypes.c_void_p(-1).value
        if not h or h == invalid:
            raise OSError("无法打开串口 %s (WinError %d)" % (port, ctypes.get_last_error()))
        self.h = h

        dcb = DCB()
        dcb.DCBlength = ctypes.sizeof(DCB)
        if not k32.GetCommState(h, ctypes.byref(dcb)):
            err = ctypes.get_last_error()
            self.close()
            raise OSError("GetCommState(%s) 失败 (WinError %d)" % (port, err))
        dcb.BaudRate = int(baud)
        dcb.ByteSize = 8
        dcb.Parity = 0      # NOPARITY
        dcb.StopBits = 0    # ONESTOPBIT
        # fBinary(1) | fDtrControl=ENABLE(0x10) | fRtsControl=ENABLE(0x1000)
        dcb.Flags = 0x1011
        if not k32.SetCommState(h, ctypes.byref(dcb)):
            err = ctypes.get_last_error()
            self.close()
            raise OSError("SetCommState(%s) 失败 (WinError %d)" % (port, err))
        k32.SetupComm(h, 262144, 262144)
        k32.EscapeCommFunction(h, 5)   # SETDTR
        k32.EscapeCommFunction(h, 3)   # SETRTS
        self.reset_input_buffer()
        self._set_timeouts(50)

    def _set_timeouts(self, ms):
        ct = self._ct
        to = self._COMMTIMEOUTS()
        # MAXDWORD / MAXDWORD / C : wait for any byte, return after C ms at most
        to.ReadIntervalTimeout = 0xFFFFFFFF
        to.ReadTotalTimeoutMultiplier = 0xFFFFFFFF
        to.ReadTotalTimeoutConstant = max(0, int(ms))
        to.WriteTotalTimeoutMultiplier = 0
        to.WriteTotalTimeoutConstant = 30000
        self._k32.SetCommTimeouts(self.h, ct.byref(to))

    def write(self, data):
        ct = self._ct
        view = memoryview(data)
        total = 0
        while total < len(view):
            chunk = bytes(view[total:total + 65536])
            n = ct.wintypes.DWORD(0)
            if not self._k32.WriteFile(self.h, chunk, len(chunk), ct.byref(n), None):
                raise OSError("串口写入失败 (WinError %d)" % ct.get_last_error())
            if n.value == 0:
                raise OSError("串口写入 0 字节")
            total += n.value
        return total

    def flush(self):
        pass

    def read(self, size=1):
        ct = self._ct
        self._set_timeouts(self.timeout * 1000.0)
        buf = ct.create_string_buffer(max(1, int(size)))
        n = ct.wintypes.DWORD(0)
        if not self._k32.ReadFile(self.h, buf, max(1, int(size)), ct.byref(n), None):
            err = ct.get_last_error()
            if err in (0, 995, 997):
                return b""
            raise OSError("串口读取失败 (WinError %d)" % err)
        return buf.raw[:n.value]

    def reset_input_buffer(self):
        try:
            self._k32.PurgeComm(self.h, 0x000C)   # PURGE_TXCLEAR | PURGE_RXCLEAR
        except Exception:
            pass

    def close(self):
        if getattr(self, "_closed", True):
            return
        self._closed = True
        try:
            self._k32.CloseHandle(self.h)
        except Exception:
            pass


class _PosixSerial:
    """Minimal POSIX (Linux / macOS) serial backend using termios + select."""

    def __init__(self, port, baud=115200):
        import termios
        self._termios = termios
        self.timeout = 0.05
        self._closed = False
        self._fd = os.open(port, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            attrs = termios.tcgetattr(self._fd)
            iflag, oflag, cflag, lflag, ispeed, ospeed, cc = attrs
            iflag &= ~(termios.IGNBRK | termios.BRKINT | termios.PARMRK | termios.ISTRIP |
                       termios.INLCR | termios.IGNCR | termios.ICRNL | termios.IXON |
                       termios.IXOFF | termios.IXANY)
            oflag &= ~termios.OPOST
            lflag &= ~(termios.ECHO | termios.ECHONL | termios.ICANON | termios.ISIG | termios.IEXTEN)
            cflag &= ~(termios.CSIZE | termios.PARENB | termios.CSTOPB)
            cflag |= termios.CS8 | termios.CREAD | termios.CLOCAL
            speed = getattr(termios, "B%d" % int(baud), termios.B115200)
            cc[termios.VMIN] = 0
            cc[termios.VTIME] = 0
            termios.tcsetattr(self._fd, termios.TCSANOW,
                              [iflag, oflag, cflag, lflag, speed, speed, cc])
            try:
                import fcntl
                fcntl.ioctl(self._fd, termios.TIOCMBIS,
                            struct.pack("I", termios.TIOCM_DTR | termios.TIOCM_RTS))
            except Exception:
                pass
        except Exception:
            try:
                os.close(self._fd)
            except Exception:
                pass
            self._fd = -1
            self._closed = True
            raise

    def write(self, data):
        import select
        view = memoryview(data)
        total = 0
        while total < len(view):
            try:
                n = os.write(self._fd, view[total:total + 65536])
            except BlockingIOError:
                select.select([], [self._fd], [], 1.0)
                continue
            if n <= 0:
                raise OSError("串口写入失败")
            total += n
        return total

    def flush(self):
        pass

    def read(self, size=1):
        import select
        try:
            r, _, _ = select.select([self._fd], [], [], max(0.0, float(self.timeout)))
        except Exception:
            return b""
        if not r:
            return b""
        try:
            return os.read(self._fd, max(1, int(size)))
        except (BlockingIOError, InterruptedError):
            return b""
        except OSError:
            return b""

    def reset_input_buffer(self):
        try:
            self._termios.tcflush(self._fd, self._termios.TCIFLUSH)
        except Exception:
            pass

    def close(self):
        if getattr(self, "_closed", True):
            return
        self._closed = True
        try:
            os.close(self._fd)
        except Exception:
            pass
        self._fd = -1


class SerialTransport:
    def __init__(self, ser, port_name):
        self.ser = ser
        self.port_name = port_name

    def write(self, data):
        self.ser.write(data)
        self.ser.flush()

    def read(self, size=1, timeout=5000):
        old = self.ser.timeout
        self.ser.timeout = max(0.001, timeout / 1000.0)
        try:
            return self.ser.read(size)
        finally:
            self.ser.timeout = old

    def read_byte(self, timeout=5000):
        data = self.read(1, timeout)
        if not data:
            raise ProtocolError("串口读超时 (%d ms)" % timeout)
        return data[0]

    def reset_input(self):
        try:
            self.ser.reset_input_buffer()
        except Exception:
            pass

    def close(self):
        try:
            self.ser.close()
        except Exception:
            pass

    @property
    def name(self):
        return self.port_name


class UsbBulkTransport:
    def __init__(self, dev, interface=0, ep_in=0x81, ep_out=0x01):
        self.dev = dev
        self.ep_in = ep_in
        self.ep_out = ep_out
        self.intf = interface
        try:
            if dev.is_kernel_driver_active(interface):
                dev.detach_kernel_driver(interface)
        except Exception:
            pass
        dev.set_configuration()
        import usb.util
        usb.util.claim_interface(dev, interface)

    def write(self, data):
        self.dev.write(self.ep_out, data, timeout=5000)

    def read(self, size=1, timeout=5000):
        return bytes(self.dev.read(self.ep_in, size, timeout=timeout))

    def read_byte(self, timeout=5000):
        data = self.read(1, timeout)
        if not data:
            raise ProtocolError("USB 读超时 (%d ms)" % timeout)
        return data[0]

    def reset_input(self):
        pass

    def close(self):
        try:
            import usb.util
            usb.util.release_interface(self.dev, self.intf)
            usb.util.dispose_resources(self.dev)
        except Exception:
            pass

    @property
    def name(self):
        return "USB(%04X:%04X)" % (ZTE_VID, ZTE_PID)


def _find_usb_device():
    try:
        import usb.core
    except ImportError:
        return None
    try:
        return usb.core.find(idVendor=ZTE_VID, idProduct=ZTE_PID)
    except Exception:
        return None


def _read_sys(path):
    try:
        with open(path, "r") as f:
            return f.read().strip().lower()
    except Exception:
        return ""


def _win_serial_candidates():
    """Scan HKLM\\SYSTEM\\CurrentControlSet\\Enum\\USB for ZTE 19d2:0256 COM ports.

    Returns [(port_name, score, desc)] sorted by score (0 = DL1 mi_00).
    """
    out = []
    seen = set()
    try:
        import winreg
    except Exception:
        return out
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\USB")
    except OSError:
        return out
    with root:
        i = 0
        while True:
            try:
                name = winreg.EnumKey(root, i)
                i += 1
            except OSError:
                break
            low = name.lower()
            if "vid_19d2" not in low or "pid_0256" not in low:
                continue
            has_dl1 = "mi_00" in low
            has_dl2 = "mi_01" in low
            if has_dl2 and not has_dl1:
                continue                      # DL2 (mi_01) is not the download port
            score = 0 if has_dl1 else 3
            try:
                sub = winreg.OpenKey(root, name)
            except OSError:
                continue
            with sub:
                j = 0
                while True:
                    try:
                        inst = winreg.EnumKey(sub, j)
                        j += 1
                    except OSError:
                        break
                    port = None
                    try:
                        dp = winreg.OpenKey(sub, inst + r"\Device Parameters")
                        with dp:
                            port = winreg.QueryValueEx(dp, "PortName")[0]
                    except OSError:
                        port = None
                    if not port:
                        continue
                    port = str(port)
                    if port.upper() in seen:
                        continue
                    seen.add(port.upper())
                    out.append((port, score, "%s\\%s" % (name, inst)))
    out.sort(key=lambda x: x[1])
    return out


def _win_all_com_ports():
    ports = []
    try:
        import winreg
        k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DEVICEMAP\SERIALCOMM")
        with k:
            i = 0
            while True:
                try:
                    val, port, _ = winreg.EnumValue(k, i)
                    i += 1
                except OSError:
                    break
                ports.append((str(port), str(val)))
    except Exception:
        pass
    return ports


def _posix_serial_candidates():
    """Scan /sys/class/tty for USB serial ports; 19d2:0256 interface 00 scores best."""
    import glob
    out = []
    devs = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    for dev in devs:
        score = 5
        desc = dev
        name = os.path.basename(dev)
        real = ""
        try:
            real = os.path.realpath("/sys/class/tty/%s/device" % name)
            parent = os.path.dirname(real)
            vid = _read_sys(os.path.join(parent, "idVendor"))
            pid = _read_sys(os.path.join(parent, "idProduct"))
            bnum = _read_sys(os.path.join(real, "bInterfaceNumber"))
            if vid and pid:
                desc = "%s  usb %s:%s if%s" % (dev, vid, pid, bnum or "?")
                if vid == "%04x" % ZTE_VID and pid == "%04x" % ZTE_PID:
                    if bnum in ("", "00"):
                        score = 0
                    elif bnum == "01":
                        score = 8          # DL2, avoid
                    else:
                        score = 3
        except Exception:
            pass
        out.append((dev, score, desc))
    out.sort(key=lambda x: x[1])
    return out


def _serial_candidates():
    if os.name == "nt":
        return _win_serial_candidates()
    return _posix_serial_candidates()


def _find_serial_port(hint=None):
    if hint:
        return hint
    for port, score, _desc in _serial_candidates():
        if score <= 3:
            return port
    return None


def _describe_serial_ports():
    lines = []
    if os.name == "nt":
        zte = _win_serial_candidates()
        if zte:
            lines.append("    识别到 ZTE 下载口 (VID_19D2&PID_0256):")
            for port, score, desc in zte:
                lines.append("      %-8s %s%s" % (port, desc, "   <- DL1" if score == 0 else ""))
        allp = _win_all_com_ports()
        if allp:
            lines.append("    系统所有 COM 口:")
            for port, val in allp:
                lines.append("      %-8s %s" % (port, val))
    else:
        cands = _posix_serial_candidates()
        if cands:
            lines.append("    系统串口:")
            for port, score, desc in cands:
                lines.append("      %-14s %s%s" % (port, desc, "   <- DL1" if score == 0 else ""))
    if not lines:
        lines.append("    （没有发现任何串口；Windows 请确认设备管理器里出现 'DL1 Interface (COMx)'）")
    return "\n".join(lines)


def _open_serial(port, baud=115200):
    """Open a serial port. Uses pyserial if installed, otherwise native backend."""
    try:
        import serial as _pyserial
    except Exception:
        _pyserial = None
    if _pyserial is not None:
        try:
            ser = _pyserial.Serial(port, baud, timeout=0.05, write_timeout=30.0)
            try:
                ser.set_buffer_size(rx_size=262144, tx_size=262144)
            except Exception:
                pass
            return ser
        except Exception:
            pass
    if os.name == "nt":
        return _WinSerial(port, baud)
    return _PosixSerial(port, baud)


def _open_transport(port_hint=None, force_usb_bulk=False):
    """Try to open the ZTE download interface. Returns Transport or None."""
    if force_usb_bulk:
        dev = _find_usb_device()
        if dev is not None:
            try:
                return UsbBulkTransport(dev)
            except Exception as e:
                warn("USB bulk 打开失败 (%s)，改用串口模式" % e)

    port = _find_serial_port(port_hint)
    if port:
        try:
            return SerialTransport(_open_serial(port), port)
        except Exception:
            return None
    return None


def wait_for_device(port_hint=None, force_usb_bulk=False, max_wait=60.0):
    step("等待设备进入下载模式 (DL1 串口 / USB bulk) ...")
    t0 = time.time()
    last_note = 0.0
    while time.time() - t0 < max_wait:
        tp = _open_transport(port_hint, force_usb_bulk)
        if tp is not None:
            return tp
        elapsed = time.time() - t0
        if elapsed - last_note >= 15.0:
            last_note = elapsed
            if elapsed > 0:
                log("    仍在等待 ... %s" % fmt_secs(elapsed))
        time.sleep(0.25)
    return None


# ---------------------------------------------------------------------------
# Download protocol (BootROM <-> openloader <-> PC)
# ---------------------------------------------------------------------------
def do_sync(tp, timeout=5000):
    tp.write(bytes([SYNC_FLAG]))
    ack = tp.read_byte(timeout)
    if ack != SYNC_ACK:
        raise ProtocolError("同步失败: 期望 0xA5，收到 0x%02X" % ack)
    return True


def do_download(tp, payload, load_addr, chunk_size=STAGE1_CHUNK, label=""):
    if isinstance(tp, SerialTransport):
        chunk_size = min(chunk_size, SERIAL_CHUNK)
    size = len(payload)
    step("下载 %s %s -> 0x%08X (chunk=0x%X)" % (label, fmt_size(size), load_addr, chunk_size))
    tp.write(bytes([DOWNLOAD_FLAG]) + struct.pack(">II", load_addr, size))
    ack = tp.read_byte(5000)
    if ack != DOWNLOAD_HEADER_ACK:
        raise ProtocolError("下载头被拒绝: 0x%02X" % ack)

    sent = 0
    t0 = time.time()
    last_print = 0.0
    is_tty = sys.stdout.isatty()
    while sent < size:
        chunk = payload[sent:sent + chunk_size]
        tp.write(chunk)
        if isinstance(tp, SerialTransport):
            time.sleep(0.012)
        sent += len(chunk)
        now = time.time()
        if now - last_print >= (0.25 if is_tty else 1.0) or sent >= size:
            last_print = now
            elapsed = max(0.001, now - t0)
            speed = (sent / 1024.0) / elapsed
            sys.stdout.write("\r    %d/%d (%d%%) @ %.0f KB/s" % (sent, size, sent * 100 // size, speed))
            sys.stdout.flush()
    sys.stdout.write("\n")
    sys.stdout.flush()

    ack = tp.read_byte(10000)
    if ack != DOWNLOAD_DONE_ACK:
        raise ProtocolError("下载校验失败: 期望 0xA7，收到 0x%02X" % ack)
    ok("下载完成并校验通过 (0xA7)")
    return True


def do_jump(tp, addr):
    step("跳转执行 -> 0x%08X" % addr)
    tp.write(bytes([RUN_FLAG]) + struct.pack(">I", addr))
    ack = tp.read_byte(5000)
    if ack == RUN_ACK:
        ok("跳转已接受 (0xA8)")
    else:
        warn("跳转 ACK 异常: 0x%02X (期望 0xA8)" % ack)
    return True


def do_joselito(tp, entry_addr):
    """CVE-2026-40003: write entry x8 to SRAM 0x81FD0 to bypass secure boot."""
    step("Joselito 漏洞绕过 secure boot (目标 0x%08X -> 0x%08X)" % (EXPLOIT_ADDR, entry_addr))
    payload = struct.pack("<I", entry_addr) * 8
    do_download(tp, payload, EXPLOIT_ADDR, chunk_size=STAGE1_CHUNK, label="exploit")
    ok("secure boot 已绕过")


def wait_for_handshake(tp, max_wait=8.0, banner="握手"):
    step("%s: 在 %s 上轮询 0x5A -> 0xA5 ..." % (banner, tp.name))
    t0 = time.time()
    while time.time() - t0 < max_wait:
        try:
            tp.reset_input()
            tp.write(bytes([SYNC_FLAG]))
            ack = tp.read(1, timeout=60)
            if ack and ack[0] in (SYNC_ACK, DOWNLOAD_DONE_ACK):
                ok("%s 成功 (%.2fs, 0x%02X)" % (banner, time.time() - t0, ack[0]))
                return True
        except Exception:
            pass
        time.sleep(0.015)
    return False


# ---------------------------------------------------------------------------
# Web Failsafe HTTP client
# ---------------------------------------------------------------------------
class FailsafeWeb:
    def __init__(self, base_url=DEFAULT_WEB):
        self.base = base_url.rstrip("/")
        # Never route LAN requests through a system proxy
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def _open(self, path, data=None, headers=None, timeout=30, method=None):
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if headers:
            for k, v in headers.items():
                req.add_header(k, v)
        return self.opener.open(req, timeout=timeout)

    def get_text(self, path, timeout=30):
        with self._open(path, timeout=timeout) as r:
            return r.read().decode("utf-8", "replace")

    def ping(self, timeout=2.5):
        try:
            with self._open("/", timeout=timeout) as r:
                r.read(64)
            return True
        except Exception:
            return False

    def wait(self, timeout=180, interval=2.0):
        t0 = time.time()
        last = 0.0
        while time.time() - t0 < timeout:
            if self.ping():
                return True
            el = time.time() - t0
            if el - last >= 10.0:
                last = el
                log("    等待 %s 上线 ... %s" % (self.base, fmt_secs(el)))
            time.sleep(interval)
        return False

    def version(self):
        return self.get_text("/version", timeout=10).strip()

    def flash_info(self):
        return self.get_text("/get_flash_info", timeout=10).strip()

    def partitions(self):
        txt = self.get_text("/get_partitions", timeout=10)
        try:
            return json.loads(txt)
        except Exception:
            return {"has_ptable": 0, "parts": []}

    def bootargs(self):
        return self.get_text("/get_bootargs", timeout=10).strip()

    def memtest(self):
        return self.get_text("/memtest", timeout=10).strip()

    # -- upload ------------------------------------------------------------
    def upload(self, part, data, custom_target=None, timeout=600):
        boundary = "----zxrescue" + os.urandom(12).hex()
        field = "full" if part in ("full", "raw") else part
        parts = []
        parts.append(("--%s\r\n" % boundary).encode())
        parts.append(('Content-Disposition: form-data; name="%s"; filename="%s.bin"\r\n' % (field, field)).encode())
        parts.append(b"Content-Type: application/octet-stream\r\n\r\n")
        parts.append(data)
        parts.append(b"\r\n")
        if part == "custom":
            parts.append(("--%s\r\n" % boundary).encode())
            parts.append(b'Content-Disposition: form-data; name="custom_target"\r\n\r\n')
            parts.append((custom_target or "0x00420000").encode())
            parts.append(b"\r\n")
        parts.append(("--%s--\r\n" % boundary).encode())
        body = b"".join(parts)

        headers = {
            "Content-Type": "multipart/form-data; boundary=%s" % boundary,
            "Content-Length": str(len(body)),
        }
        with self._open("/upload", data=body, headers=headers, timeout=timeout, method="POST") as r:
            return r.read().decode("utf-8", "replace").strip()

    # -- erase / write -----------------------------------------------------
    def flash_phase(self, mode, total, timeout=180):
        assert mode in ("erase", "write")
        written = 0
        stall = 0
        errors = 0
        t0 = time.time()
        last_print = 0.0
        is_tty = sys.stdout.isatty()
        while True:
            try:
                txt = self.get_text("/flash_step?mode=%s&offset=%d" % (mode, written), timeout=timeout)
                j = json.loads(txt)
                errors = 0
            except Exception as e:
                errors += 1
                if errors > 10:
                    raise RescueError("%s 阶段通信失败: %s" % (mode, e))
                time.sleep(min(1.5 * errors, 6.0))
                continue

            if j.get("status") != "ok":
                raise RescueError("%s 阶段设备返回错误: %s" % (mode, j.get("msg") or j))

            w = int(j.get("written", 0))
            done = int(j.get("done", 0))
            now = time.time()
            if done or now - last_print >= (0.25 if is_tty else 1.0):
                last_print = now
                el = max(0.001, now - t0)
                speed = (w / 1024.0) / el
                extra = ""
                if mode == "erase" and "erase_ms" in j:
                    extra = " erase_ms=%s" % j.get("erase_ms")
                elif mode == "write" and "write_ms" in j:
                    extra = " write_ms=%s" % j.get("write_ms")
                sys.stdout.write(
                    "\r    %s: %d/%d (%d%%) @ %.0f KB/s%s"
                    % (mode, w, total, w * 100 // max(1, total), speed, extra)
                )
                sys.stdout.flush()
            if done:
                sys.stdout.write("\n")
                sys.stdout.flush()
                ok("%s 阶段完成: %d/%d 字节 (%.1fs)" % (mode, w, total, time.time() - t0))
                return w
            if w <= written:
                stall += 1
                if stall > 6:
                    raise RescueError("%s 阶段无进展 (offset=%d)" % (mode, written))
                time.sleep(0.3)
            else:
                stall = 0
                written = w

    # -- backup / readback -------------------------------------------------
    def backup_to_file(self, part, out_path, progress=True, timeout=300):
        t0 = time.time()
        tmp = out_path + ".part"
        h = hashlib.sha256()
        got = 0
        last_print = 0.0
        is_tty = sys.stdout.isatty()
        try:
            with self._open("/backup?part=%s" % part, timeout=timeout) as r:
                clen = r.headers.get("Content-Length")
                total = int(clen) if clen and clen.isdigit() else 0
                with open(tmp, "wb") as f:
                    while True:
                        chunk = r.read(256 * 1024)
                        if not chunk:
                            break
                        f.write(chunk)
                        h.update(chunk)
                        got += len(chunk)
                        now = time.time()
                        if progress and (now - last_print >= (0.25 if is_tty else 1.0)):
                            last_print = now
                            if total:
                                sys.stdout.write(
                                    "\r    读取 %s: %d/%d (%d%%)" % (part, got, total, got * 100 // total)
                                )
                            else:
                                sys.stdout.write("\r    读取 %s: %d B" % (part, got))
                            sys.stdout.flush()
            if progress:
                sys.stdout.write("\n")
                sys.stdout.flush()
            os.replace(tmp, out_path)
        except Exception:
            try:
                if os.path.exists(tmp):
                    os.remove(tmp)
            except Exception:
                pass
            raise
        return got, h.hexdigest(), time.time() - t0

    def verify_readback(self, part, data, timeout=180):
        """Stream /backup?part=... and compare the first len(data) bytes."""
        if part == "custom":
            warn("custom 目标不支持自动回读校验，已跳过")
            return None
        try:
            r = self._open("/backup?part=%s" % part, timeout=timeout)
        except urllib.error.HTTPError as e:
            warn("设备不支持回读校验 (HTTP %s)，跳过" % e.code)
            return None
        except Exception as e:
            warn("回读校验连接失败 (%s)，跳过" % e)
            return None

        h = hashlib.sha256()
        got = 0
        mismatch_at = None
        t0 = time.time()
        last_print = 0.0
        is_tty = sys.stdout.isatty()
        try:
            with r:
                clen = r.headers.get("Content-Length")
                total = int(clen) if clen and clen.isdigit() else 0
                while True:
                    chunk = r.read(256 * 1024)
                    if not chunk:
                        break
                    h.update(chunk)
                    if mismatch_at is None and got < len(data):
                        n = min(len(chunk), len(data) - got)
                        if chunk[:n] != data[got:got + n]:
                            for i in range(n):
                                if chunk[i] != data[got + i]:
                                    mismatch_at = got + i
                                    break
                    got += len(chunk)
                    now = time.time()
                    if now - last_print >= (0.25 if is_tty else 1.0):
                        last_print = now
                        if total:
                            sys.stdout.write(
                                "\r    回读校验 %s: %d/%d (%d%%)" % (part, got, total, got * 100 // total)
                            )
                        else:
                            sys.stdout.write("\r    回读校验 %s: %d B" % (part, got))
                        sys.stdout.flush()
            if last_print:
                sys.stdout.write("\n")
                sys.stdout.flush()
        except Exception as e:
            if last_print:
                sys.stdout.write("\n")
                sys.stdout.flush()
            warn("回读校验中断 (%s)" % e)
            return None

        if got < len(data):
            warn("回读校验失败: 设备返回 %d 字节，少于镜像 %d 字节" % (got, len(data)))
            return False
        if mismatch_at is not None:
            warn("回读校验失败: 第 %d 字节 (0x%X) 不一致" % (mismatch_at, mismatch_at))
            return False
        ok("回读校验通过: 已比对前 %s 逐字节一致 (设备回读 %s, sha256=%s, %.1fs)"
           % (fmt_size(len(data)), fmt_size(got), h.hexdigest(), time.time() - t0))
        return True

    def reboot(self):
        try:
            self.get_text("/reboot", timeout=10)
            return True
        except Exception:
            # the device drops the link immediately, which is expected
            return True


def parse_flash_info_mb(text):
    m = re.search(r"Size:\s*(\d+)\s*MB", text or "")
    return int(m.group(1)) if m else None


def parse_size_str(text):
    """Parse '3168 KB' / '8 MB' / '0x00488000' / '3244032' -> bytes (or None)."""
    if text is None:
        return None
    if isinstance(text, int):
        return text
    t = str(text).strip().lower().replace(",", "")
    m = re.match(r"^(0x[0-9a-f]+|\d+)\s*(b|kb|kib|k|mb|mib|m)?$", t)
    if not m:
        return None
    try:
        val = int(m.group(1), 0)
    except ValueError:
        try:
            val = int(m.group(1), 10)
        except ValueError:
            return None
    mult = {"": 1, "b": 1, "k": 1024, "kb": 1024, "kib": 1024,
            "m": 1024 * 1024, "mb": 1024 * 1024, "mib": 1024 * 1024}[m.group(2) or ""]
    return val * mult


def parse_partition_sizes(parts_json):
    """Turn /get_partitions JSON into {name: {'offset': int|None, 'size': int|None}}."""
    out = {}
    if not isinstance(parts_json, dict):
        return out
    for p in parts_json.get("parts") or []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        name = str(p.get("name")).strip().lower()
        out[name] = {
            "offset": parse_size_str(p.get("offset")),
            "size": parse_size_str(p.get("size")),
        }
    return out


def open_browser(url):
    """Open the Web Failsafe URL in the user's default browser (best effort)."""
    if os.name != "nt" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        if sys.platform.startswith("linux") and not os.environ.get("BROWSER"):
            warn("当前没有图形环境，无法自动打开浏览器，请手动访问: %s" % url)
            return False
    try:
        import webbrowser
        if webbrowser.open(url, new=2):
            ok("已用默认浏览器打开 %s" % url)
            return True
    except Exception as e:
        warn("自动打开浏览器失败: %s" % e)
    warn("请手动在浏览器打开: %s" % url)
    return False


def parse_upload_reply(reply):
    """Reply is '<size> <digest>' or '<size>' (older failsafe builds may return 'fail').

    NOTE: some uboot_failsafe builds echo a non-standard digest here, so callers
    must NOT treat the digest as a trustworthy MD5 — use the readback check.
    """
    txt = (reply or "").strip()
    m = re.match(r"^(\d+)(?:\s+([0-9a-fA-F]{32}))?$", txt)
    if not m:
        raise RescueError("设备 /upload 返回异常: %r" % txt[:120])
    return int(m.group(1)), (m.group(2) or "").lower()


# ---------------------------------------------------------------------------
# High-level operations
# ---------------------------------------------------------------------------
def print_boot_instructions():
    log("")
    log("=" * 70)
    log("  需要把设备切到 BootROM 下载模式（脚本会一直等待，随时可 Ctrl-C 退出）：")
    log("    1. 拔掉 USB、断电池（如有）；")
    log("    2. 用镊子把主板背面 BOOT 与 1.8V 两个焊盘短接并保持；")
    log("    3. 插入 USB 上电，等电脑出现 'DL1 Interface (COMx)'；")
    log("    4. 松开短接，脚本会自动接管，无需其它操作。")
    log("  Windows 10/11 自带 usbser 驱动，一般不用装任何东西；")
    log("  若设备管理器里一直没有 DL1 串口，再安装 ZTE USB 驱动或换 USB 口/线重试。")
    log("  Linux 需要 dialout 组权限，或直接指定 --port /dev/ttyACM0")
    log("=" * 70)
    log("")


def do_ramboot(args, web=None):
    """Two-stage RAM boot into uboot_failsafe. Returns True on success."""
    want_browser = bool(getattr(args, "browser", False))
    if web is not None and web.ping():
        ok("设备已在 Web Failsafe 模式 (%s)，无需重新引导" % args.web_url)
        if want_browser:
            open_browser(args.web_url)
        else:
            log("    浏览器请手动打开: %s" % args.web_url)
        return True

    stage1 = load_stage1(args.stage1)
    stage2 = load_stage2(args.stage2)
    stage1, entry_for_exploit = prepare_stage1(stage1, args.sram)

    log("=" * 70)
    log("  ZX297520V3 两段式 RAM 引导 -> uboot_failsafe")
    log("    stage1: %s -> SRAM 0x%08X" % (fmt_size(len(stage1)), args.sram))
    log("    stage2: %s -> DDR  0x%08X" % (fmt_size(len(stage2)), args.ddr))
    log("    exploit: %s" % ("启用 (CVE-2026-40003)" if args.exploit else "禁用"))
    log("=" * 70)

    print_boot_instructions()

    wait_total = args.wait
    t_start = time.time()
    tp = None
    while True:
        if wait_total and time.time() - t_start > wait_total:
            fail("等待设备超时 (%s)" % fmt_secs(wait_total))
            log("    当前串口情况:")
            log(_describe_serial_ports())
            log("    仍未出现 DL1 时：检查 BOOT 与 1.8V 是否短接牢靠、USB 线是否支持数据、")
            log("    或直接指定串口: --port COM22（Linux: --port /dev/ttyACM0）")
            return False
        remain = (wait_total - (time.time() - t_start)) if wait_total else 60.0
        tp = wait_for_device(args.port, args.usb_bulk, max_wait=min(60.0, max(1.0, remain)))
        if tp is None:
            if wait_total and time.time() - t_start > wait_total:
                fail("等待设备超时 (%s)" % fmt_secs(wait_total))
                return False
            if not wait_total:
                log("    继续等待（Ctrl-C 退出）...")
            continue
        log("")
        log("---- 阶段 1: BootROM (%s) ----" % tp.name)
        if wait_for_handshake(tp, max_wait=8.0, banner="BootROM 握手"):
            break
        warn("该串口没有握手响应，关闭后重新扫描")
        tp.close()
        tp = None
        time.sleep(0.3)

    try:
        if args.exploit:
            do_joselito(tp, entry_for_exploit)
        do_download(tp, stage1, args.sram, chunk_size=STAGE1_CHUNK, label="stage1")
        do_jump(tp, args.sram)
        time.sleep(0.5)

        log("")
        log("---- 阶段 2: Openloader (%s) ----" % tp.name)
        if not wait_for_handshake(tp, max_wait=30.0, banner="Openloader 握手"):
            fail("Openloader 握手失败：检查 stage1 是否匹配 / DDR 是否正常")
            tp.close()
            return False
        do_download(tp, stage2, args.ddr, chunk_size=STAGE2_CHUNK, label="stage2")
        do_jump(tp, args.ddr)
        try:
            tp.close()
        except Exception:
            pass
    except KeyboardInterrupt:
        try:
            tp.close()
        except Exception:
            pass
        raise
    except RescueError as e:
        try:
            tp.close()
        except Exception:
            pass
        fail(str(e))
        return False

    log("")
    log("=" * 70)
    ok("uboot_failsafe 已载入 DDR 并运行")
    log("    Web Failsafe 地址: %s" % args.web_url)
    log("    首次进入需等 RNDIS 网卡枚举 + DHCP 拿地址（一般 5~20 秒）")
    log("=" * 70)

    if not getattr(args, "no_wait_web", False):
        w = web or FailsafeWeb(args.web_url)
        if not w.wait(timeout=args.web_wait):
            warn("等待 Web 界面超时 (%ds)：检查电脑是否拿到 192.168.72.x 地址" % args.web_wait)
            log("    当前串口情况:")
            log(_describe_serial_ports())
            return False
        ok("Web Failsafe 已在线")
    if want_browser:
        open_browser(args.web_url)
    else:
        log("    浏览器请手动打开: %s  （自动打开可加 --browser）" % args.web_url)
    return True


def ensure_failsafe(args, allow_ramboot=True):
    web = FailsafeWeb(args.web_url)
    if allow_ramboot and not web.ping():
        # 设备可能刚进 failsafe，RNDIS/DHCP 还在就绪中，先短暂等待
        for _ in range(3):
            time.sleep(1.0)
            if web.ping():
                break
    if web.ping():
        ok("Web Failsafe 已在线: %s" % args.web_url)
        return web
    if not allow_ramboot:
        raise RescueError(
            "无法连接 %s：设备不在 Web Failsafe 模式，或电脑没有拿到 192.168.72.x 地址" % args.web_url
        )
    if not do_ramboot(args, web=web):
        raise RescueError("RAM 引导失败")
    if not web.wait(timeout=args.web_wait):
        raise RescueError("等待 Web Failsafe (%s) 上线超时" % args.web_url)
    ok("Web Failsafe 已在线: %s" % args.web_url)
    return web


def print_device_summary(web):
    try:
        log("    固件: %s" % web.version().replace("\n", " | "))
    except Exception as e:
        warn("读取 /version 失败: %s" % e)
    try:
        fi = web.flash_info()
        log("    闪存: %s" % fi)
    except Exception as e:
        warn("读取 /get_flash_info 失败: %s" % e)
    try:
        parts = web.partitions()
        plist = parts.get("parts") or []
        if plist:
            log("    分区 (动态分区表=%s):" % parts.get("has_ptable"))
            for p in plist:
                log("      %-10s offset=%-10s size=%s" % (p.get("name"), p.get("offset"), p.get("size")))
    except Exception as e:
        warn("读取 /get_partitions 失败: %s" % e)


def cmd_status(args):
    web = FailsafeWeb(args.web_url)
    if not web.ping():
        fail("无法连接 %s" % args.web_url)
        log("    设备可能不在 Web Failsafe 模式。运行 `python %s ramboot` 进入。" % os.path.basename(__file__))
        return 2
    ok("Web Failsafe 在线: %s" % args.web_url)
    print_device_summary(web)
    try:
        log("    bootargs: %s" % web.bootargs())
    except Exception:
        pass
    try:
        log("    memtest:")
        for line in web.memtest().splitlines():
            log("      " + line)
    except Exception:
        pass
    return 0


def cmd_backup(args):
    part = (args.part or "full").lower()
    if part == "raw":
        part = "full"
    out = args.output or ("%s_backup_%s.bin" % (part, time.strftime("%Y%m%d-%H%M%S")))
    web = ensure_failsafe(args, allow_ramboot=not args.no_ramboot)
    print_device_summary(web)
    if part != "full":
        parts = web.partitions()
        names = [p.get("name") for p in (parts.get("parts") or [])]
        if names and part not in names:
            raise RescueError("设备上没有分区 '%s'（可用: %s）" % (part, ", ".join(names)))
    step("从设备读取 %s -> %s" % (part, out))
    try:
        size, sha, dt = web.backup_to_file(part, out)
    except urllib.error.HTTPError as e:
        raise RescueError("备份失败: HTTP %s（分区不存在或闪存未识别）" % e.code)
    ok("备份完成: %s, %s, sha256=%s, %.1fs" % (out, fmt_size(size), sha, dt))
    return 0


def _local_part_size(part):
    if part in PART_TABLE_8M:
        return PART_TABLE_8M[part][1]
    if part == "full":
        return FLASH_SIZE_8M
    return None


def cmd_flash(args):
    img = args.image
    if not os.path.isfile(img):
        raise RescueError("找不到镜像文件: %s" % img)
    data = open(img, "rb").read()
    size = len(data)
    if size == 0:
        raise RescueError("镜像文件为空: %s" % img)
    md5 = md5_hex(data)
    sha = sha256_hex(data)

    part = (args.part or "rootfs").lower()
    if part == "raw":
        part = "full"
    if part in PROTECTED_PARTS:
        raise RescueError("分区 '%s' 受保护，禁止通过本脚本刷写" % part)
    if part not in FLASHABLE_PARTS:
        raise RescueError("未知目标 '%s'（可选: %s）" % (part, ", ".join(FLASHABLE_PARTS)))
    if part == "custom" and not args.target:
        raise RescueError("--part custom 需要同时指定 --target（分区名或十六进制偏移，如 0x00420000）")

    # Local pre-checks (UZ901 8MB layout is only a hint; the device report is authoritative)
    if part == "full":
        if size < 1024 * 1024 or size > 64 * 1024 * 1024 or size % 4096 != 0:
            raise RescueError(
                "整片镜像大小异常: %s（应为 4~64MB 且为 4096 字节整数倍，UZ901 为 8MB = 8,388,608 B）"
                % fmt_size(size)
            )
        if size != FLASH_SIZE_8M:
            warn("整片镜像为 %s，不是 UZ901 常见的 8MB；连接后将按设备报告的闪存容量校验" % fmt_size(size))
    elif part in PART_TABLE_8M:
        hint_size = PART_TABLE_8M[part][1]
        if size > hint_size:
            warn("%s 镜像 %s 超过 UZ901 布局的 %s；连接后以设备分区表为准校验，不匹配会中止"
                 % (part, fmt_size(size), fmt_size(hint_size)))

    log("")
    log("=" * 70)
    log("  刷写计划")
    log("    镜像    : %s" % os.path.abspath(img))
    log("    大小    : %s" % fmt_size(size))
    log("    md5     : %s" % md5)
    log("    sha256  : %s" % sha)
    log("    目标    : %s" % part)
    if part in PART_TABLE_8M:
        off, psz, desc = PART_TABLE_8M[part]
        log("    参考位置: 0x%08X ~ 0x%08X (%s)  %s" % (off, off + psz, fmt_size(psz), desc))
        log("              (UZ901 8MB 布局，仅作参考；实际以设备分区表为准)")
    if part == "custom":
        log("    自定义  : %s" % args.target)
    if part in ("full", "uboot", "nvrofs", "imagefs", "userdata"):
        warn("这是高风险目标：写错会破坏引导/基带/校准数据，请确认镜像来自本机备份！")
    if part == "full":
        warn("整片写入会覆盖 zloader/nvrofs/uboot/imagefs/rootfs/userdata 全部内容！")
    if part == "rootfs" and size < PART_TABLE_8M["rootfs"][1]:
        log("    注意    : 镜像小于 UZ901 rootfs 分区 (3,244,032 B)，只写前 %d 字节，属正常" % size)
    log("=" * 70)

    if not args.yes:
        try:
            ans = input("确认继续请输入大写 YES: ").strip()
        except EOFError:
            ans = ""
        if ans != "YES":
            fail("已取消")
            return 1

    web = ensure_failsafe(args, allow_ramboot=not args.no_ramboot)
    print_device_summary(web)

    # Re-check against what the device actually reports (authoritative for any ZX297520V3 board)
    try:
        fi = web.flash_info()
        mb = parse_flash_info_mb(fi)
        if mb:
            flash_bytes = mb * 1024 * 1024
            if part == "full" and size != flash_bytes:
                raise RescueError(
                    "设备报告闪存 %d MB (%s)，整片镜像却是 %s；请提供 %d MB 的完整备份"
                    % (mb, fmt_size(flash_bytes), fmt_size(size), mb)
                )
            if part != "full" and size > flash_bytes:
                raise RescueError(
                    "镜像 %s 超过设备闪存总容量 %d MB" % (fmt_size(size), mb)
                )
            if mb != 8:
                warn("设备闪存容量为 %d MB（UZ901 通常为 8MB），脚本按实际容量校验" % mb)
    except RescueError:
        raise
    except Exception:
        pass

    try:
        parts = web.partitions()
        psizes = parse_partition_sizes(parts)
        if part not in ("full", "custom") and psizes:
            if part not in psizes:
                raise RescueError("设备分区表中没有 '%s'（可用: %s）"
                                  % (part, ", ".join(sorted(psizes))))
            dsz = psizes[part].get("size")
            if dsz:
                if size > dsz:
                    raise RescueError(
                        "%s 镜像 %s 超过设备分区大小 %s（设备 /get_partitions 报告）"
                        % (part, fmt_size(size), fmt_size(dsz))
                    )
                hint = _local_part_size(part)
                if hint and dsz != hint:
                    log("    设备分区 %s 大小 %s 与 UZ901 布局 (%s) 不同，按设备为准"
                        % (part, fmt_size(dsz), fmt_size(hint)))
    except RescueError:
        raise
    except Exception:
        pass

    if args.backup_before:
        step("刷写前先备份整片 flash -> %s" % args.backup_before)
        try:
            bsize, bsha, bdt = web.backup_to_file("full", args.backup_before)
            ok("备份完成: %s, %s, sha256=%s" % (args.backup_before, fmt_size(bsize), bsha))
        except Exception as e:
            raise RescueError("刷写前备份失败: %s" % e)

    # ---- upload ----
    log("")
    step("上传镜像到设备内存 (%s) ..." % fmt_size(size))
    t0 = time.time()
    reply = web.upload(part, data, custom_target=args.target)
    try:
        usize, umd5 = parse_upload_reply(reply)
    except RescueError:
        raise
    if usize != size:
        raise RescueError("设备收到的长度不符: 设备=%d 本地=%d" % (usize, size))
    if umd5 and umd5 == md5:
        ok("上传完成，设备回报长度与 MD5 一致 (%s, md5=%s, %.1fs)"
           % (fmt_size(usize), umd5, time.time() - t0))
    else:
        warn("设备回报的摘要与本地 MD5 不一致（部分 uboot_failsafe 的 /upload 回显摘要不可靠），"
             "已按长度确认上传完整，最终以写入后的回读校验为准")
        ok("上传完成: 设备已收到 %s (%.1fs)" % (fmt_size(usize), time.time() - t0))

    # ---- erase / write ----
    log("")
    step("擦除目标区域 ...")
    web.flash_phase("erase", size)
    log("")
    step("写入镜像 ...")
    web.flash_phase("write", size)

    # ---- verify readback ----
    verify_rc = None
    if not args.no_verify:
        log("")
        step("回读校验 ...")
        verify_rc = web.verify_readback(part, data)
        if verify_rc is False:
            if args.strict_verify:
                raise RescueError("回读校验失败（--strict-verify）")
            warn("回读校验未通过；如设备能正常启动可忽略，否则请重新刷写")

    # ---- reboot ----
    if not args.no_reboot:
        log("")
        step("请求重启 ...")
        web.reboot()
        ok("已发送重启命令")
    log("")
    log("=" * 70)
    ok("刷写流程结束")
    log("  请拔掉 USB 再重新插上（冷启动），等待 30~60 秒：")
    log("    - 电脑应出现 RNDIS 网卡，浏览器访问 http://192.168.100.1/")
    log("    - 若使用定制 rootfs，SSH: ssh admin@192.168.100.1")
    log("=" * 70)
    return 0


# ---------------------------------------------------------------------------
# Interactive menu (used by the double-click desktop launcher)
# ---------------------------------------------------------------------------
MENU_BANNER = r"""
======================================================================
  ZX297520V3 / UZ901 一键救砖工具   v%s
  适用: ZX297520V3 + SPI NOR 闪存（UZ901 V1.6 8MB 已实测；
        其它同平台设备按设备报告的闪存容量与分区表校验）
  免安装: 不需要 pip 安装任何组件；Windows 10/11 自带串口驱动
======================================================================"""


def _ask(prompt, default=None):
    try:
        s = input(prompt)
    except EOFError:
        return None
    s = s.strip()
    if s == "" and default is not None:
        return default
    return s


def _clean_path(s):
    if s is None:
        return None
    s = s.strip()
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1]
    return os.path.expanduser(s)


def _default_image_path():
    for cand in ("rootfs_flash.bin",
                 os.path.join(os.path.dirname(os.path.abspath(__file__)), "rootfs_flash.bin")):
        if os.path.isfile(cand):
            return cand
    return None


def _menu_flash(base_args, part):
    default_img = _default_image_path()
    hint = (" [直接回车 = %s]" % default_img) if default_img else ""
    p = _ask("镜像文件路径（可直接把文件拖进本窗口）%s: " % hint, default=default_img or "")
    if p is None:
        return
    p = _clean_path(p)
    if not p:
        warn("未输入镜像路径")
        return
    if not os.path.isfile(p):
        fail("找不到镜像文件: %s" % p)
        return
    ns = argparse.Namespace(**vars(base_args))
    ns.image = p
    ns.part = part
    ns.target = None
    ns.yes = False
    ns.no_ramboot = False
    ns.no_verify = False
    ns.strict_verify = False
    ns.no_reboot = False
    ns.backup_before = None
    if part == "custom":
        t = _ask("自定义目标（分区名或十六进制偏移，如 0x00420000）: ")
        if not t:
            warn("已取消")
            return
        ns.target = t.strip()
    rc = cmd_flash(ns)
    if rc == 0:
        ok("操作完成")


def _menu_flash_advanced(base_args):
    log("")
    log("  目标分区:")
    log("    a) full      整片 flash（必须与设备闪存容量完全一致，高危）")
    log("    b) imagefs   内核 + 基带固件 (jffs2)")
    log("    c) uboot     U-Boot")
    log("    d) nvrofs    只读 NV 校准 / 配置")
    log("    e) userdata  用户数据")
    log("    f) custom    自定义分区名或偏移")
    log("    0) 返回")
    c = (_ask("请选择 [a-f/0]: ") or "").lower()
    part = {"a": "full", "b": "imagefs", "c": "uboot",
            "d": "nvrofs", "e": "userdata", "f": "custom"}.get(c)
    if not part:
        return
    _menu_flash(base_args, part)


def _menu_ramboot(base_args):
    ns = argparse.Namespace(**vars(base_args))
    ans = _ask("进入 Web Failsafe 后自动用默认浏览器打开界面? [Y/n] ", default="Y")
    if ans is None:
        return
    ns.browser = ans.strip().lower() not in ("n", "no", "0", "否")
    if do_ramboot(ns):
        if not ns.browser:
            log("")
            log("  请在浏览器中手动打开: %s" % ns.web_url)
            log("  （若页面打不开：等 10~20 秒让电脑拿到 192.168.72.x 地址后刷新）")


def _menu_backup(base_args):
    log("")
    part = _ask("要备份的分区 [full=整片(默认) / rootfs / imagefs / uboot / nvrofs / userdata]: ",
                default="full")
    if part is None:
        return
    part = (part or "full").strip().lower()
    out = _ask("保存到文件 [回车=自动命名 %s_backup_<时间>.bin]: " % part, default="")
    ns = argparse.Namespace(**vars(base_args))
    ns.part = part
    ns.output = _clean_path(out) if out else None
    ns.no_ramboot = False
    rc = cmd_backup(ns)
    if rc == 0:
        ok("操作完成")


def cmd_menu(base_args):
    log(MENU_BANNER % VERSION)
    while True:
        log("")
        log("  1) 刷写 rootfs 镜像（最常用：修复系统 / 换定制系统）")
        log("  2) 刷写其它分区或整片恢复（高级，高风险）")
        log("  3) 只进入 Web Failsafe（可选自动 / 手动打开浏览器）")
        log("  4) 备份设备 flash")
        log("  5) 查看设备状态")
        log("  6) 离线自检")
        log("  0) 退出")
        c = _ask("请选择 [0-6]: ")
        if c is None or c == "0":
            return 0
        try:
            if c == "1":
                _menu_flash(base_args, "rootfs")
            elif c == "2":
                _menu_flash_advanced(base_args)
            elif c == "3":
                _menu_ramboot(base_args)
            elif c == "4":
                _menu_backup(base_args)
            elif c == "5":
                cmd_status(base_args)
            elif c == "6":
                _self_test()
            else:
                warn("无效选择: %s" % c)
        except KeyboardInterrupt:
            log("")
            warn("已中断（Ctrl-C），返回菜单。若设备停在下载模式，重新断电再短接即可。")
        except RescueError as e:
            fail(str(e))
        except urllib.error.URLError as e:
            fail("网络错误: %s" % e)
        except Exception as e:
            fail("出错: %s" % e)


# ---------------------------------------------------------------------------
# self-test (offline; also run in CI)
# ---------------------------------------------------------------------------
class _MockTransport:
    def __init__(self, ack_map):
        self.ack_map = ack_map
        self.writes = []
        self._rx = bytearray()
        self.name = "MOCK"

    def write(self, data):
        self.writes.append(bytes(data))
        b = bytes(data)
        if b == bytes([SYNC_FLAG]):
            self._rx.append(self.ack_map["sync"])
        elif b[:1] == bytes([DOWNLOAD_FLAG]):
            self._rx.append(self.ack_map["dl_hdr"])
        elif b[:1] == bytes([RUN_FLAG]):
            self._rx.append(self.ack_map["run"])

    def read(self, size=1, timeout=5000):
        out = bytes(self._rx[:size])
        del self._rx[:len(out)]
        return out

    def read_byte(self, timeout=5000):
        d = self.read(1, timeout)
        if not d:
            raise ProtocolError("mock timeout")
        return d[0]

    def reset_input(self):
        pass

    def close(self):
        pass


def _self_test():
    # 1) embedded payloads
    s1 = load_stage1()
    s2 = load_stage2()
    assert len(s1) == 4384, len(s1)
    assert len(s2) == 301480, len(s2)
    assert sha256_hex(s1) == STAGE1_SHA256
    assert sha256_hex(s2) == STAGE2_SHA256
    has_hdr, entry = check_header(s1)
    assert has_hdr and entry == 0x000821B9, (has_hdr, hex(entry))

    # 2) default header builder
    raw = b"\x11\x22\x33\x44" * 16
    hdr = build_default_header(len(raw), 0x000821B9)
    assert len(hdr) == HEADER_SIZE
    assert hdr[4:12] == HEADER_MAGIC
    assert struct.unpack_from("<I", hdr, 12)[0] == len(raw)
    assert struct.unpack_from("<I", hdr, 408)[0] == 0x000821B9
    assert check_header(hdr + raw) == (True, 0x000821B9)

    # 3) protocol with mock transport
    tp = _MockTransport({
        "sync": SYNC_ACK, "dl_hdr": DOWNLOAD_HEADER_ACK,
        "run": RUN_ACK,
    })
    # emulate 0xA7 after each download by injecting when payload length reached
    orig_write = tp.write
    payload_total = {"need": 0, "got": 0}

    def write_wrap(data):
        orig_write(data)
        b = bytes(data)
        if b[:1] == bytes([DOWNLOAD_FLAG]):
            payload_total["need"] = struct.unpack(">I", b[5:9])[0]
            payload_total["got"] = 0
        elif payload_total["need"] and payload_total["got"] < payload_total["need"]:
            payload_total["got"] += len(b)
            if payload_total["got"] >= payload_total["need"]:
                tp._rx.append(DOWNLOAD_DONE_ACK)
                payload_total["need"] = 0
    tp.write = write_wrap
    do_sync(tp)
    do_download(tp, b"\xAA" * 256, 0x82000, chunk_size=128, label="test")
    do_jump(tp, 0x82000)
    do_joselito(tp, 0x821B9)

    # 3b) parsers / helpers
    assert parse_flash_info_mb("ZD25LQ64A | ID: 0x5E4017 | Size: 8 MB | ok") == 8
    assert parse_size_str("3168 KB") == 3168 * 1024
    assert parse_size_str("8 MB") == 8 * 1024 * 1024
    assert parse_size_str("0x00488000") == 0x488000
    assert parse_size_str("3244032") == 3244032
    ps = parse_partition_sizes({"parts": [
        {"name": "rootfs", "offset": "0x00488000", "size": "3168 KB"},
        {"name": "userdata", "offset": "0x007A0000", "size": "384 KB"},
    ]})
    assert ps["rootfs"]["size"] == 3244032 and ps["rootfs"]["offset"] == 0x488000
    assert ps["userdata"]["size"] == 384 * 1024
    assert isinstance(_describe_serial_ports(), str)
    _m = md5_hex(b"abc")
    assert parse_upload_reply("3 " + _m) == (3, _m)
    assert parse_upload_reply("3") == (3, "")

    # 4) local mock failsafe HTTP server
    import http.server
    import socketserver

    img = bytes(range(256)) * 40          # 10,240 bytes
    part_size = 16384
    state = {"upload": None, "phase": {}, "rebooted": False, "bogus_md5": False}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body, ctype="text/plain; charset=utf-8"):
            if isinstance(body, str):
                body = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            p = self.path
            if p == "/":
                self._send("<html>mock</html>")
            elif p == "/version":
                self._send("U-Boot 2027.01 [ZX297520V3 Web Failsafe]\nVersion: mock\n")
            elif p == "/get_flash_info":
                self._send("ZD25LQ64A | ID: 0x5E4017 | Size: 8 MB | Single SPI (mock) | ok")
            elif p == "/get_partitions":
                self._send(json.dumps({
                    "has_ptable": 1,
                    "parts": [{"name": "rootfs", "offset": "0x00488000", "size": "16 KB"}],
                }), "application/json")
            elif p == "/get_bootargs":
                self._send("root=/dev/mtdblock4 rootfstype=squashfs console=ttyS1,921600")
            elif p == "/memtest":
                self._send("ram_size = 0x02000000 (32 MB)\n")
            elif p.startswith("/flash_step"):
                q = p.split("?", 1)[1] if "?" in p else ""
                mode = "erase" if "mode=erase" in q else ("write" if "mode=write" in q else "both")
                m = re.search(r"offset=(\d+)", q)
                off = int(m.group(1)) if m else 0
                total = len(state["upload"] or b"")
                step_sz = 4096
                nxt = min(total, off + step_sz)
                self._send(json.dumps({
                    "status": "ok", "phase": 1 if mode == "erase" else 2,
                    "written": nxt, "total": total, "done": 1 if nxt >= total else 0,
                    "elapsed_ms": 1, "erase_ms": 1, "write_ms": 1,
                }), "application/json")
            elif p.startswith("/backup"):
                m = re.search(r"part=([a-zA-Z0-9_]+)", p)
                part = m.group(1) if m else "full"
                if part != "rootfs":
                    self.send_error(404, "Partition not found")
                    return
                body = (state["upload"] or b"") + b"\x00" * (part_size - len(state["upload"] or b""))
                self._send(body, "application/octet-stream")
            elif p == "/reboot":
                state["rebooted"] = True
                self._send("OK")
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/upload":
                self.send_error(404)
                return
            n = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(n)
            if b'name="rootfs"' not in body or img not in body:
                self._send("fail")
                return
            state["upload"] = img
            digest = "0123456789abcdef0123456789abcdef" if state.get("bogus_md5") else md5_hex(img)
            self._send("%d %s" % (len(img), digest))

    class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = Server(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        web = FailsafeWeb("http://127.0.0.1:%d" % port)
        assert web.ping()
        assert parse_flash_info_mb(web.flash_info()) == 8
        assert web.partitions()["parts"][0]["name"] == "rootfs"
        reply = web.upload("rootfs", img)
        usize, umd5 = parse_upload_reply(reply)
        assert usize == len(img) and umd5 == md5_hex(img)
        assert web.flash_phase("erase", len(img)) == len(img)
        assert web.flash_phase("write", len(img)) == len(img)
        assert web.verify_readback("rootfs", img) is True
        # corrupt readback must fail
        bad = bytearray(img)
        bad[100] ^= 0xFF
        assert web.verify_readback("rootfs", bytes(bad)) is False
        web.reboot()
        assert state["rebooted"]

        # 4b) end-to-end cmd_flash against the mock device (bogus /upload digest + device-size check)
        import tempfile
        fd, img_path = tempfile.mkstemp(suffix="_rootfs.bin")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(img)
            state["rebooted"] = False
            state["bogus_md5"] = True
            ns = argparse.Namespace(
                image=img_path, part="rootfs", target=None, yes=True,
                no_ramboot=True, no_verify=False, strict_verify=False,
                no_reboot=False, backup_before=None,
                web_url="http://127.0.0.1:%d" % port, web_wait=5,
                port=None, usb_bulk=False, wait=10,
                stage1=None, stage2=None, sram=STAGE1_BASE,
                ddr=STAGE2_BASE_MAINLINE, exploit=True,
            )
            assert cmd_flash(ns) == 0
            assert state["rebooted"]
            # image larger than the partition reported by the device must be rejected
            with open(img_path, "wb") as f:
                f.write(img + b"\x00" * 4096 * 4)   # 26624 B > 16 KB partition
            state["bogus_md5"] = False
            try:
                cmd_flash(ns)
                raise AssertionError("oversize image should have been rejected")
            except RescueError:
                pass
        finally:
            try:
                os.remove(img_path)
            except OSError:
                pass
    finally:
        srv.shutdown()
        srv.server_close()

    # 5) CLI parses
    p = build_parser()
    a = p.parse_args(["flash", "rootfs_flash.bin", "--part", "rootfs", "--yes"])
    assert a.image == "rootfs_flash.bin" and a.part == "rootfs" and a.yes
    assert p.parse_args(["ramboot"]).browser is False
    assert p.parse_args(["ramboot", "--browser"]).browser is True
    assert p.parse_args(["ramboot", "--no-browser"]).browser is False
    assert p.parse_args(["menu"]).cmd == "menu"
    ok("self-test passed (v%s)" % VERSION)
    return 0


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser():
    epilog = """\
适用设备: ZX297520V3 + SPI NOR 闪存（UZ901 V1.6 8MB 已实测；其它同平台设备连接后
          按设备 /get_flash_info 与 /get_partitions 的回报校验闪存容量和分区大小）

示例:
  python zx_rescue.py                                        # 交互式菜单（推荐/双击入口）
  python zx_rescue.py flash rootfs_flash.bin                 # 刷 rootfs（自动引导 + 校验 + 重启）
  python zx_rescue.py flash rootfs_flash.bin --no-ramboot    # 设备已在 failsafe 时跳过 RAM 引导
  python zx_rescue.py flash full_8M.bin --part full --yes    # 整片 8MB 恢复（高危）
  python zx_rescue.py flash imagefs.bin --part imagefs       # 刷内核/基带 imagefs
  python zx_rescue.py backup full -o backup_8M.bin           # 备份整片 flash
  python zx_rescue.py backup rootfs -o rootfs_backup.bin     # 只备份 rootfs
  python zx_rescue.py ramboot --browser                      # 只进 Web Failsafe 并自动开浏览器
  python zx_rescue.py ramboot --no-browser                   # 只进 Web Failsafe，手动开浏览器
  python zx_rescue.py status                                 # 查看设备状态
  python zx_rescue.py self-test                              # 离线自检
"""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--web-url", default=DEFAULT_WEB,
                        help="Web Failsafe 地址 [默认 %s]" % DEFAULT_WEB)
    common.add_argument("--web-wait", type=int, default=120,
                        help="等待 Web Failsafe 上线秒数 [默认 120]")
    common.add_argument("--port", default=None,
                        help="指定下载串口（如 COM22 / /dev/ttyACM0），默认自动识别 DL1")
    common.add_argument("--usb-bulk", action="store_true",
                        help="优先用 pyusb 原始 USB bulk 端点（需要 libusb/WinUSB 驱动）")
    common.add_argument("--wait", type=int, default=1800,
                        help="等待设备进入下载模式的秒数，0=一直等 [默认 1800]")
    common.add_argument("--stage1", default=None,
                        help="自定义 stage1 (openloader) 文件，默认用内嵌版本")
    common.add_argument("--stage2", default=None,
                        help="自定义 stage2 (uboot_failsafe) 文件，默认用内嵌版本")
    common.add_argument("--sram", type=lambda x: int(x, 0), default=STAGE1_BASE,
                        help="stage1 加载地址 [默认 0x%08X]" % STAGE1_BASE)
    common.add_argument("--ddr", type=lambda x: int(x, 0), default=STAGE2_BASE_MAINLINE,
                        help="stage2 加载地址 [默认 0x%08X]" % STAGE2_BASE_MAINLINE)
    common.add_argument("--no-exploit", dest="exploit", action="store_false",
                        help="禁用 Joselito secure boot 绕过（默认启用）")
    common.set_defaults(exploit=True)

    p = argparse.ArgumentParser(
        prog="zx_rescue.py",
        description="ZX297520V3 (UZ901/MF920U) 一键救砖/刷机脚本：BootROM -> openloader -> uboot_failsafe -> flash（零第三方依赖）",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=epilog,
    )
    p.add_argument("--version", action="version", version="zx_rescue.py " + VERSION)
    sub = p.add_subparsers(dest="cmd")

    sp = sub.add_parser("menu", parents=[common],
                        help="交互式菜单（双击桌面启动脚本时使用）")

    sp = sub.add_parser("flash", parents=[common],
                        help="刷写镜像：自动 RAM 引导 + 上传 + 擦除 + 写入 + 回读校验 + 重启")
    sp.add_argument("image", help="要刷写的镜像文件")
    sp.add_argument("--part", default="rootfs",
                    help="目标分区: rootfs(默认)/full/imagefs/uboot/nvrofs/userdata/custom")
    sp.add_argument("--target", default=None,
                    help="--part custom 时的目标（分区名或偏移如 0x00420000）")
    sp.add_argument("-y", "--yes", action="store_true", help="跳过交互确认")
    sp.add_argument("--no-ramboot", action="store_true",
                    help="不自动做 RAM 引导（设备已在 Web Failsafe 时用）")
    sp.add_argument("--no-verify", action="store_true", help="跳过回读校验")
    sp.add_argument("--strict-verify", action="store_true",
                    help="回读校验失败时直接报错退出")
    sp.add_argument("--no-reboot", action="store_true", help="刷完不自动重启")
    sp.add_argument("--backup-before", default=None, metavar="FILE",
                    help="刷写前先把整片 flash 备份到 FILE")

    sp = sub.add_parser("backup", parents=[common],
                        help="通过 failsafe Web 读取整片/分区 flash 备份")
    sp.add_argument("part", nargs="?", default="full",
                    help="要备份的分区: full(默认)/rootfs/imagefs/uboot/nvrofs/userdata")
    sp.add_argument("-o", "--output", default=None, help="输出文件（默认 <part>_backup_<时间>.bin）")
    sp.add_argument("--no-ramboot", action="store_true", help="不自动做 RAM 引导")

    sp = sub.add_parser("ramboot", parents=[common],
                        help="只做两段式 RAM 引导进入 uboot_failsafe Web 界面")
    sp.add_argument("--no-wait-web", action="store_true", help="载入后不等待 Web 上线")
    grp = sp.add_mutually_exclusive_group()
    grp.add_argument("--browser", dest="browser", action="store_true",
                     help="Web Failsafe 上线后自动用默认浏览器打开界面")
    grp.add_argument("--no-browser", dest="browser", action="store_false",
                     help="不自动打开浏览器，只打印地址（默认）")
    sp.set_defaults(browser=False)

    sp = sub.add_parser("status", parents=[common], help="查看 Web Failsafe 状态/闪存/分区/bootargs")
    sp = sub.add_parser("self-test", help="离线自检（无需硬件）")

    return p


def main(argv=None):
    _setup_stdout()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.cmd:
        try:
            interactive = sys.stdin is not None and sys.stdin.isatty()
        except Exception:
            interactive = False
        if not interactive:
            parser.print_help()
            return 0
        args = parser.parse_args(["menu"])
    try:
        if args.cmd == "menu":
            return cmd_menu(args)
        if args.cmd == "flash":
            return cmd_flash(args)
        if args.cmd == "backup":
            return cmd_backup(args)
        if args.cmd == "ramboot":
            if not do_ramboot(args):
                return 1
            return 0
        if args.cmd == "status":
            return cmd_status(args)
        if args.cmd == "self-test":
            return _self_test()
        parser.print_help()
        return 0
    except KeyboardInterrupt:
        log("")
        warn("已中断（Ctrl-C）。若设备停在下载模式，重新断电再短接即可。")
        return 130
    except RescueError as e:
        fail(str(e))
        return 1
    except urllib.error.URLError as e:
        fail("网络错误: %s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
