# Xiaomi

Material shared by Xiaomi MIoT devices whose Wi-Fi module talks to a separate appliance MCU over serial.

- [MIoT serial protocol](miot.md): the module–MCU protocol and the MCU firmware update.
- [OpenBeken MIoT driver](openbeken/README.md): behaviour, verification and limits; its
  [Wi-Fi setup and recovery](openbeken/PROVISIONING.md).
- [Cloud firmware](cloud/README.md): Xiaomi login, firmware lookup and verified downloads into a device's `ref/`.

## Devices

| Directory           | Device                               | Module    | Platform                        |
| ------------------- | ------------------------------------ | --------- | ------------------------------- |
| [fan_p45](fan_p45/) | Smart Tower Fan 2 (`xiaomi.fan.p45`) | MHCWB5G-B | [BL602](../../platforms/bl602/) |
