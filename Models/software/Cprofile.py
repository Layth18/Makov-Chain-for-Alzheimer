import cProfile
import pstats
from Models.web.predictive_model import CovariateMarkovModel

def simulate_heavy_load():
    # 1. Instantiate the model class 
    # (Ensure these paths point to where your actual CSVs are located)
    model = CovariateMarkovModel(
        matrix_path="output/markov_transition_matrix.csv", 
        pairs_path="output/patient_transitions_pairs.csv"
    )
    
    print("\nRunning simulated workload...")
    # 2. Run the forecast loop to build up measurable execution time
    for _ in range(10000):
        # Using the actual method name and parameters from your class
        model.forecast(delta_months=60, hippocampus_z=-1.5, mmse_raw=27)

if __name__ == '__main__':
    print("Starting profiler...")
    
    # Initialize and run the profiler
    profiler = cProfile.Profile()
    profiler.enable()
    simulate_heavy_load()
    profiler.disable()
    
    # Format and print the results
    stats = pstats.Stats(profiler).sort_stats('cumtime')
    print("\n--- TOP 10 BOTTLENECKS ---")
    stats.print_stats(10)