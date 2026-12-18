# 상황 슬롯별 에셋 프롬프트

챕터마다 같은 10개 상황 슬롯을 사용합니다. 선택한 화풍의 영문 스타일 블록에 해당 슬롯의 영문 장면 프롬프트를 붙입니다. 프랑스 대혁명은 [스테인드글라스 화풍](styles/stained-glass.md)을 사용합니다. `{historical_setting}`에는 챕터의 시대와 장소를 넣습니다.

에셋 키 규칙은 `{chapter_id}_scene_{scene_id:02d}`입니다. `scene_id`는 1~10의 정수이며 두 자리로 표기합니다. 예를 들어 `ch1_revolution`의 에셋 키 범위는 `ch1_revolution_scene_01`부터 `ch1_revolution_scene_10`까지입니다.

## 01. 대성공, 군림

- 구도는 단상 위의 주인공을 중심으로 좌우에 수행원과 군중을 배치합니다.
- 배경은 빛바랜 양피지색 하늘과 탁한 황토색 궁정으로 구성합니다.
- 복장은 왕족이나 귀족의 짧은 예복 재킷, 장식 띠와 각진 왕관으로 신분을 드러냅니다.

```text
In {historical_setting}, center a triumphant ruler on a high dais with
symmetrical rows of attendants and onlookers. Use a faded parchment sky
and an ochre court. Dress the ruler in a fitted ceremonial jacket, a sash,
trousers, and an angular crown.
```

## 02. 위기, 도망

- 구도는 깊숙한 골목과 화면 가장자리로 달아나는 인물을 대각선으로 잇습니다.
- 배경은 바랜 청회색 하늘과 짙은 청록색 골목으로 구성합니다.
- 복장은 해진 작업복 상의, 기운 바지와 짧은 두건으로 도망 중인 평민의 처지를 드러냅니다.

```text
In {historical_setting}, show a fugitive in patched trousers and a worn
worker's tunic fleeing through a narrow alley toward the edge of the frame.
Angle the walls toward the exit beneath a faded blue-gray sky and frame the
passage with subdued teal stone.
```

## 03. 투옥, 절망

- 구도는 굵은 창살 뒤에 고개를 떨군 죄수와 높은 작은 창을 배치합니다.
- 배경은 탁한 남회색 벽과 창 너머의 바랜 회청색 하늘로 구성합니다.
- 복장은 장식 없는 거친 상의와 바지로 죄수의 신분을 나타냅니다.

```text
In {historical_setting}, frame a seated prisoner behind heavy bars, head
bowed below a small high window. Use muted indigo-gray masonry and faded
blue panes beyond the window. Dress the prisoner in a rough plain tunic
and trousers.
```

## 04. 선동, 카리스마

- 구도는 낮은 연단에서 팔을 뻗은 연설자에게 광장 군중의 시선을 모읍니다.
- 배경은 탁한 주황색 하늘과 바랜 적갈색 석조 광장으로 구성합니다.
- 복장은 혁명군의 각진 제복 재킷, 장식 띠와 바지를 사용합니다.

```text
In {historical_setting}, place a charismatic speaker with an extended arm on
a low platform and turn the square's crowd toward the speaker. Use a dusty
orange sky and faded brick-red paving. Dress the speaker in a revolutionary
uniform jacket, sash, and trousers.
```

## 05. 대혼돈, 아수라장

- 구도는 뒤집힌 장터 수레를 중심으로 서로 다른 방향으로 흩어지는 인물을 배치합니다.
- 배경은 탁한 황토색 하늘, 바랜 벽돌색 가판대와 회갈색 바닥으로 구성합니다.
- 복장은 상인의 앞치마와 작업 바지, 병사의 단정한 제복을 구분합니다.

```text
In {historical_setting}, anchor a chaotic marketplace around an overturned
cart while figures scatter in different directions. Use a muted ochre sky,
faded brick-red stalls, and gray-brown paving. Distinguish merchants wearing
work aprons over trousers from soldiers in fitted uniforms.
```

## 06. 몰락, 처형

- 구도는 처형대 앞에서 고개를 숙인 몰락한 인물과 멀찍이 물러선 군중을 배치합니다.
- 배경은 바랜 회보라색 하늘과 탁한 적갈색 광장으로 구성합니다.
- 복장은 색이 바랜 귀족 예복과 경비병의 제복을 구분합니다.

```text
In {historical_setting}, show a disgraced figure bowing before an execution
platform while a distant crowd stands in silence. Use a faded gray-violet
sky and dull red-brown stone. Dress the fallen figure in a worn noble
jacket and trousers, and dress the guards in period uniforms.
```

## 07. 굴복, 타협

- 구도는 낮은 협상 탁자 양쪽에 인물을 배치하고 가운데에서 합의의 표시로 손을 맞잡게 합니다.
- 배경은 바랜 양피지색 벽과 탁한 올리브색 바닥으로 구성합니다.
- 복장은 정돈된 귀족 재킷과 평민 대표의 소박한 상의, 각자의 시대에 맞는 바지로 구분합니다.

```text
In {historical_setting}, frame two figures on opposite sides of a low
negotiation table clasping hands at its center. Use pale parchment walls
and a muted olive floor. Distinguish a noble in a tailored jacket from a
common delegate in a plain tunic, with period trousers for both.
```

## 08. 허무, 방관

- 구도는 넓은 빈 광장을 중심에 두고 화면 가장자리에 등을 돌린 인물 한 명을 배치합니다.
- 배경은 바랜 옅은 푸른색 하늘, 탁한 회색 바닥과 닫힌 상점으로 구성합니다.
- 복장은 평민의 단색 작업복 상의와 검소한 바지를 사용합니다.

```text
In {historical_setting}, leave the center of a wide square empty. Place a
lone bystander turned away at the edge and close the shops behind them.
Use a faded pale blue sky and muted gray paving. Dress the bystander in
a plain work tunic and simple trousers.
```

## 09. 조력, 헌신

- 구도는 인물 한 명이 다른 인물이 일어설 수 있게 손을 내밀고 뒤에서 동료가 보급품을 건네는 모습으로 구성합니다.
- 배경은 빛바랜 푸른색 하늘과 탁한 황갈색의 길로 구성합니다.
- 복장은 조력자의 평민 작업복 및 바지와 보급품을 든 병사의 제복을 구분합니다.

```text
In {historical_setting}, center one figure reaching down to help another
stand while an ally passes supplies behind them. Use a faded blue sky
and a dusty tan road. Dress the helper in plain work clothes and trousers,
and dress the supply carrier in a period soldier's uniform.
```

## 10. 추방, 유배

- 구도는 화면 한쪽에 닫히는 성문을 두고 반대쪽으로 길과 여행자가 멀어지게 합니다.
- 배경은 탁한 주황색 하늘, 바랜 회갈색 산과 길로 구성합니다.
- 복장은 여행자의 짧은 두건, 튼튼한 바지와 작은 짐 보따리로 구성합니다.

```text
In {historical_setting}, place a closing city gate at one side and show
a lone exile following a road away from it. Use a dusty orange sky and
faded gray-brown hills. Give the traveler a short hood, sturdy trousers,
and a small travel bundle.
```
