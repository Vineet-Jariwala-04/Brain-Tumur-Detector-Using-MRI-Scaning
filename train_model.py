import numpy as np
import tensorflow as tf
from sklearn.metrics import classification_report, confusion_matrix
from tensorflow.keras.callbacks import EarlyStopping, ReduceLROnPlateau
from tensorflow.keras.layers import Conv2D, Dense, Dropout, Flatten, MaxPooling2D
from tensorflow.keras.models import Sequential
from tensorflow.keras.preprocessing.image import ImageDataGenerator

# 1. Dataset Parameters
train_dir = 'dataset/Training'
test_dir = 'dataset/Testing'
IMG_HEIGHT, IMG_WIDTH = 128, 128
BATCH_SIZE = 32
EPOCHS = 15

# 2. Data Preprocessing & Augmentation (Performance Improvement)
train_datagen = ImageDataGenerator(
    rescale=1.0 / 255.0,
    rotation_range=20,
    width_shift_range=0.1,
    height_shift_range=0.1,
    zoom_range=0.1,
    horizontal_flip=True,
    fill_mode='nearest',
)

test_datagen = ImageDataGenerator(rescale=1.0 / 255.0)

# Load Images from Directory
train_generator = train_datagen.flow_from_directory(
    train_dir,
    target_size=(IMG_HEIGHT, IMG_WIDTH),
    batch_size=BATCH_SIZE,
    class_mode='categorical',
    shuffle=True,
)

test_generator = test_datagen.flow_from_directory(
    test_dir,
    target_size=(IMG_HEIGHT, IMG_WIDTH),
    batch_size=BATCH_SIZE,
    class_mode='categorical',
    shuffle=False,
)

# 3. Build Convolutional Neural Network (CNN) Architecture
model = Sequential([
    # First Conv Block
    Conv2D(
        32,
        (3, 3),
        activation='relu',
        input_shape=(IMG_HEIGHT, IMG_WIDTH, 3),
    ),
    MaxPooling2D(pool_size=(2, 2)),
    # Second Conv Block
    Conv2D(64, (3, 3), activation='relu'),
    MaxPooling2D(pool_size=(2, 2)),
    # Third Conv Block
    Conv2D(128, (3, 3), activation='relu'),
    MaxPooling2D(pool_size=(2, 2)),
    # Dense Classifier Layers
    Flatten(),
    Dense(128, activation='relu'),
    Dropout(0.5),  # Dropout regularization to prevent overfitting
    Dense(4, activation='softmax'),  # 4 multi-class outputs
])

# 4. Compile Model
model.compile(
    optimizer='adam', loss='categorical_crossentropy', metrics=['accuracy']
)

# Display Model Architecture Summary
model.summary()

# 5. Callbacks for Training Optimization
callbacks = [
    EarlyStopping(
        monitor='val_loss', patience=5, restore_best_weights=True
    ),
    ReduceLROnPlateau(monitor='val_loss', factor=0.2, patience=3, min_lr=1e-6),
]

# 6. Train the CNN Model
print('\n--- Starting Training ---')
history = model.fit(
    train_generator,
    epochs=EPOCHS,
    validation_data=test_generator,
    callbacks=callbacks,
)

# 7. Evaluate Model on Test Set
print('\n--- Evaluating Model ---')
test_loss, test_acc = model.evaluate(test_generator)
print(f'Test Accuracy: {test_acc * 100:.2f}%')
print(f'Test Loss: {test_loss:.4f}')

# Generate Classification Report & Confusion Matrix
test_generator.reset()
predictions = model.predict(test_generator)
y_pred = np.argmax(predictions, axis=1)
y_true = test_generator.classes
class_labels = list(test_generator.class_indices.keys())

print('\nConfusion Matrix:')
print(confusion_matrix(y_true, y_pred))

print('\nClassification Report:')
print(classification_report(y_true, y_pred, target_names=class_labels))

# 8. Save Trained Model
model_filename = 'brain_tumor_model.keras'
model.save(model_filename)
print(f"\nModel saved successfully as '{model_filename}'!")