


import torch
import torch.nn as nn
import torch.optim as optim
import matplotlib.pyplot as plt

torch.manual_seed(42)

# ==========================================
# 1. 숫자 비트맵 데이터
# ==========================================
patterns = [
    # 숫자 0
    ["01110",
     "10001",
     "10001",
     "10001",
     "10001",
     "10001",
     "10001",
     "10001",
     "01110"],

    # 숫자 1
    ["00100",
     "01100",
     "00100",
     "00100",
     "00100",
     "00100",
     "00100",
     "00100",
     "01110"],

    # 숫자 2
    ["01110",
     "10001",
     "00001",
     "00001",
     "00010",
     "00100",
     "01000",
     "10000",
     "11111"],

    # 숫자 3
    ["11110",
     "00001",
     "00001",
     "00001",
     "01110",
     "00001",
     "00001",
     "00001",
     "11110"],

    # 숫자 4
    ["00010",
     "00110",
     "01010",
     "10010",
     "10010",
     "11111",
     "00010",
     "00010",
     "00010"],

    # 숫자 5
    ["11111",
     "10000",
     "10000",
     "10000",
     "11110",
     "00001",
     "00001",
     "10001",
     "01110"],

    # 숫자 6
    ["01110",
     "10000",
     "10000",
     "10000",
     "11110",
     "10001",
     "10001",
     "10001",
     "01110"],

    # 숫자 7
    ["11111",
     "00001",
     "00010",
     "00010",
     "00100",
     "00100",
     "01000",
     "01000",
     "01000"],

    # 숫자 8
    ["01110",
     "10001",
     "10001",
     "10001",
     "01110",
     "10001",
     "10001",
     "10001",
     "01110"],

    # 숫자 9
    ["01110",
     "10001",
     "10001",
     "10001",
     "01111",
     "00001",
     "00001",
     "00001",
     "01110"]
]

# ==========================================
# 2. 학습 데이터 생성
# ==========================================
X = torch.tensor([
    [int(b) for b in "".join(p)]
    for p in patterns
], dtype=torch.float32)

T = torch.arange(10, dtype=torch.long)

print("Input shape:", X.shape)
print("Target:", T)

# ==========================================
# 3. 3층 신경망 정의
# ==========================================
class NeuralNetwork(nn.Module):

    def __init__(self):
        super().__init__()

        self.fc1 = nn.Linear(45, 5)
        self.fc2 = nn.Linear(5, 10)

    def forward(self, x):

        h = torch.sigmoid(self.fc1(x))
        y = self.fc2(h)

        return y

model = NeuralNetwork()

print(model)

# ==========================================
# 4. 손실함수 및 최적화 알고리즘
# ==========================================
criterion = nn.CrossEntropyLoss()

optimizer = optim.Adam(
    model.parameters(),
    lr=0.01
)

EPOCHS = 3000
loss_history = []

# ==========================================
# 5. 신경망 학습
# ==========================================
model.train()

for epoch in range(EPOCHS):

    # 순전파
    Y = model(X)

    # 오차 계산
    loss = criterion(Y, T)

    # 기존 기울기 초기화
    optimizer.zero_grad()

    # 역전파
    loss.backward()

    # 가중치 갱신
    optimizer.step()

    loss_history.append(loss.item())

    if (epoch + 1) % 300 == 0:
        print(
            f"Epoch {epoch+1}, "
            f"Loss={loss.item():.6f}"
        )

# ==========================================
# 6. 학습 데이터 인식
# ==========================================
model.eval()

with torch.no_grad():

    Y = model(X)
    probability = torch.softmax(Y, dim=1)
    predicted = torch.argmax(Y, dim=1)

    accuracy = (
        (predicted == T).float().mean()
    )

    for i in range(10):
        print(
            f"Actual: {i}, "
            f"Predicted: {predicted[i].item()}"
        )

    print(f"Accuracy: {accuracy.item()*100:.2f}%")

# ==========================================
# 7. 손상된 숫자 인식
# ==========================================
test = X[8].clone()

# 임의의 3개 비트 반전
indices = torch.randperm(45)[:3]
test[indices] = 1 - test[indices]

with torch.no_grad():

    Y = model(test.reshape(1, 45))
    prob = torch.softmax(Y, dim=1)
    result = torch.argmax(prob, dim=1)

print("Original number: 8")
print("Recognized number:", result.item())
print("Confidence:", prob.max().item())

# ==========================================
# 8. 비트맵 출력
# ==========================================
plt.figure(figsize=(5, 5))
plt.imshow(test.reshape(9, 5), cmap="binary")
plt.title(f"Recognized: {result.item()}")
plt.xticks([])
plt.yticks([])
plt.show()

# ==========================================
# 9. 학습 오차 그래프
# ==========================================
plt.plot(loss_history)
plt.xlabel("Epoch")
plt.ylabel("Loss")
plt.title("Training Loss")
plt.grid()
plt.show()

# ==========================================
# 10. 학습 모델 저장
# ==========================================
torch.save(
    model.state_dict(),
    "digit_model.pth"
)
