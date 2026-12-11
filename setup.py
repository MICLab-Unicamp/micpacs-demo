import os
import sys
import subprocess
import kagglehub
import pydicom
import pandas as pd
from tqdm import tqdm

seed = 42

# Download latest version
path = kagglehub.competition_download('rsna-pneumonia-detection-challenge')
print("Path to competition files:", path)

images_root = os.path.join(path, 'stage_2_train_images')

# Read the class info file
class_info_file = os.path.join(path, 'stage_2_detailed_class_info.csv')
df = pd.read_csv(class_info_file)
df = df.drop_duplicates(subset='patientId', keep='first')

# Add the class label to the StudyDescription field of the DICOM files for the sampled files
input_paths = {}
for index, row in tqdm(df.iterrows(), total=len(df), desc="Adding class labels to DICOM files"):
    patient_id = row['patientId']
    class_label = row['class']
    dicom_file_path = os.path.join(images_root, f'{patient_id}.dcm')
    dicom_data = pydicom.dcmread(dicom_file_path)
    dicom_data.StudyDescription = class_label
    dicom_data.save_as(dicom_file_path)
    input_paths[patient_id] = dicom_file_path
    df.at[index, 'PatientSex'] = str(dicom_data.get('PatientSex', '')).strip() or 'Unknown'
    df.at[index, 'PatientAge'] = str(dicom_data.get('PatientAge', '')).strip() or 'Unknown'

# Randomly sample 10 rows from each finding and 15 rows from the 'Normal' class
small_sample = pd.concat([
    df[df['class'] == 'Lung Opacity'].sample(n=10, random_state=seed),
    df[df['class'] == 'No Lung Opacity / Not Normal'].sample(n=10, random_state=seed),
    df[df['class'] == 'Normal'].sample(n=15, random_state=seed)
])
df = df.drop(small_sample.index)

# Randomly sample 100 rows from each finding and 150 rows from the 'Normal' class
medium_sample = pd.concat([
    df[df['class'] == 'Lung Opacity'].sample(n=100, random_state=seed),
    df[df['class'] == 'No Lung Opacity / Not Normal'].sample(n=100, random_state=seed),
    df[df['class'] == 'Normal'].sample(n=150, random_state=seed)
])
df = df.drop(medium_sample.index)

os.makedirs('data', exist_ok=True)
small_sample.to_csv('data/small_sample.csv', index=False)
medium_sample.to_csv('data/medium_sample.csv', index=False)
print("Sampled data saved to 'data/small_sample.csv' and 'data/medium_sample.csv'.")

small_sample_paths = list(small_sample['patientId'].map(input_paths))
medium_sample_paths = list(medium_sample['patientId'].map(input_paths))

# Upload each DICOM file to the PACS with the appropriate data origin and attributes values.
subprocess.run(
    [sys.executable, "scripts/upload.py", *small_sample_paths,
    "--forward", "--data-origin", "rsna-pneumonia-detection-challenge", "--attributes", "sample=small"],
    check=True,
)
subprocess.run(
    [sys.executable, "scripts/upload.py", *medium_sample_paths,
    "--forward", "--data-origin", "rsna-pneumonia-detection-challenge", "--attributes", "sample=medium"],
    check=True,
)
subprocess.run(
    [sys.executable, "scripts/upload.py", images_root,
    "--forward", "--data-origin", "rsna-pneumonia-detection-challenge"],
    check=True,
)